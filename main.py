import os
from typing import List
from dotenv import load_dotenv
from documents import DOCUMENTS, DISTRACTOR_DOCUMENTS
import chromadb
from google import genai
from google.genai import types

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

naive_rag("What was ACME's total revenue in Q3 2024?")
