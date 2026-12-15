import os
import re 
from typing import List, Dict, Tuple
from dotenv import load_dotenv
from documents import DOCUMENTS, DISTRACTOR_DOCUMENTS
import chromadb
from google import genai
from google.genai import types
from rank_bm25 import BM25Okapi

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY not found in .env")

client = genai.Client(api_key=GEMINI_API_KEY)

# print("Gemini key loaded :",GEMINI_API_KEY is not None)

DOCUMENTS = DOCUMENTS + DISTRACTOR_DOCUMENTS

# print(f"Loaded {len(DOCUMENTS)} document")
# for doc in DOCUMENTS:
#     print(f"{doc['title']} ({len(doc['content'].split())} words)")

def chunk_recursive(text: str, max_size: int) -> List[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks = []

    for para in paragraphs:
        words = para.split()
        if len(words) <= max_size:
            chunks.append(para)
        else:
            sentence = para.replace(". ", ".\n").split("\n")
            current, current_len = [], 0
            for sent in sentence:
                sent_len = len(sent.split())
                if current_len + sent_len > max_size and current:
                    chunks.append(" ".join(current))
                    current, current_len = [sent], sent_len
                else:
                    current.append(sent)
                    current_len += sent_len
            if current:
                chunks.append(" ".join(current))
    return [c for c in chunks if len(c.split()) > 10]


# sample = DOCUMENTS[0]["content"]
# recursive = chunk_recursive(sample, max_size=100)
# print("\n" + "=" * 60)
# print("RECURSIVE CHUNKING")
# print("=" * 60)
# for i, c in enumerate(recursive[:3]):
#     print(f"\nChunk {i+1} ({len(c.split())} words):")
#     print(c[:150], "...")


####Naive Rag 

def get_embeddings(
    texts: List[str],
    model: str = "gemini-embedding-001",
    task_type: str = "RETRIEVAL_DOCUMENT"
) -> List[List[float]]:

    cleaned = [t.replace("\n", " ").strip() for t in texts]
    response = client.models.embed_content(
        model=model,
        contents=cleaned,
        config=types.EmbedContentConfig(
            task_type=task_type
        )
    )
    return [embedding.values for embedding in response.embeddings]


def get_embedding(text: str) -> List[float]:
    return get_embeddings(
        [text],
        task_type="RETRIEVAL_QUERY"
    )[0]


#chunk all documents

all_chunks = []
chunk_meta = []

for doc in DOCUMENTS:
    chunks = chunk_recursive(doc["content"], max_size=100)
    for chunk in chunks:
        all_chunks.append(chunk)
        chunk_meta.append({
            "title": doc["title"],
            "source": doc["source"]
        })


# print(f"Total chunks: {len(all_chunks)}")
# for doc in DOCUMENTS:
#     n = sum(1 for m in chunk_meta if m["title"] == doc["title"])
#     print(f"  {doc['title']}: {n} chunks")


#Embed and store in ChromaDB

chroma = chromadb.Client()

try:
    chroma.delete_collection("naive_rag")
except Exception:
    pass

collection = chroma.create_collection(
    "naive_rag",
    metadata={"hnsw:space": "cosine"}
)

embs = get_embeddings(all_chunks)

collection.add(
    ids=[f"chunk_{i}" for i in range(len(all_chunks))],
    embeddings=embs,
    documents=all_chunks,
    metadatas=chunk_meta
)

#The naive RAG query function

def naive_rag(question: str, k: int = 5, verbose: bool = True) -> str:

    results = collection.query(
        query_embeddings=[get_embedding(question)],
        n_results=k
    )

    docs = results["documents"][0]
    metas = results["metadatas"][0]
    dists = results["distances"][0]

    if verbose:
        print(f"\n🔍 Query: '{question}'")
        print(f"\nRetrieved {len(docs)} chunks:")

        for i, (d, m, dist) in enumerate(zip(docs, metas, dists)):
            print(f"  [{i+1}] dist={dist:.3f} | {m['title']}")
            print(f"      {d[:80]}...")

    context = "\n".join(
        f"[Source: {m['title']}]\n{d}"
        for d, m in zip(docs, metas)
    )

    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"""Answer based ONLY on the context below.
    If the context doesn't have the answer, say \"I don't have enough information.\"
    Cite your sources.

    Context:
    {context}

    Question: {question}

    Answer:""",
        config=types.GenerateContentConfig(temperature=0)
    )

    answer = resp.text
    if verbose:
        print(f"\n💬 Answer:\n{answer}")
    return answer
print(f" Built on Naive Rag {len(all_chunks)} chunks")
naive_rag("What is the Slack rollback command and what are the security requirements for remote workers?")

##Hybrid search BM25 index keyword

def tokenize(text: str) -> List[str]:
    """Simple whitespace + lowercase tokenizer for BM25."""
    return re.findall(r'\w+', text.lower())

# Build BM25 index over the same chunks
bm25 = BM25Okapi([tokenize(c) for c in all_chunks])
print(f" Built BM25 index over {len(all_chunks)} chunks")

# --- Reciprocal Rank Fusion ---

def reciprocal_rank_fusion( 
    semantic: List[Tuple[int, float]],
    keyword: List[Tuple[int, float]],
    k: int = 60
) -> List[Tuple[int, float]]:
    """
    Merge two ranked lists with RRF.
    Simple, effective, no hyperparameters to tune.
    """
    scores = {}
    for rank, (idx, _) in enumerate(semantic):
        scores[idx] = scores.get(idx, 0) + 1 / (k + rank + 1)
    for rank, (idx, _) in enumerate(keyword):
        scores[idx] = scores.get(idx, 0) + 1 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


# --- Hybrid search function ---

def hybrid_search(question: str, k: int = 5) -> List[Dict]:
    """Combine semantic + BM25 with RRF."""

    candidate_count = min(20, len(all_chunks))
    if candidate_count == 0:
        return []

    # Semantic search (broad, top 20)
    sem = collection.query(
        query_embeddings=[get_embedding(question)],
        n_results=candidate_count
    )
    sem_ranked = [
        (int(chunk_id.split("_")[1]), dist)
        for chunk_id, dist in zip(sem["ids"][0], sem["distances"][0])
    ]

    # BM25 keyword search (top 20)
    scores = bm25.get_scores(tokenize(question))
    bm25_ranked = sorted(
        enumerate(scores),
        key=lambda x: x[1],
        reverse=True
    )[:candidate_count]

    # Fuse
    fused = reciprocal_rank_fusion(sem_ranked, bm25_ranked)

    return [
        {"chunk": all_chunks[idx], "meta": chunk_meta[idx], "score": sc}
        for idx, sc in fused[:k]
    ]


# --- The hybrid RAG query function ---

def hybrid_rag(question: str, k: int = 5, verbose: bool = True) -> str:
    """RAG with hybrid search."""
    results = hybrid_search(question, k)

    if verbose:
        print(f"\n🔍 Query: '{question}'")
        print(f"\nRetrieved {len(results)} chunks (hybrid):")
        for i, r in enumerate(results):
            print(f"  [{i+1}] RRF={r['score']:.4f} | {r['meta']['title']}")
            print(f"      {r['chunk'][:80]}...")

    context = "\n".join(
        f"[Source: {r['meta']['title']}]\n{r['chunk']}" for r in results
    )

    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"""Answer based ONLY on the context below.
    If the context doesn't have the answer, say \"I don't have enough information.\"
    Cite your sources.

    Context:
    {context}

    Question: {question}

    Answer:""",
            config=types.GenerateContentConfig(temperature=0)
        )

    answer = resp.text
    if verbose:
        print(f"\n Answer:\n{answer}")
    return answer
hybrid_rag("What is the Slack rollback command and what are the security requirements for remote workers?")