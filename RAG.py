import os 
import hashlib
import re
import numpy as np 
from typing import List,Dict,Tuple
from dotenv import load_dotenv
from documents import DOCUMENTS, DISTRACTOR_DOCUMENTS
load_dotenv()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# print("Gemini key loaded :",GEMINI_API_KEY is not None)

DOCUMENTS = DOCUMENTS + DISTRACTOR_DOCUMENTS
# print(f"Loaded {len(DOCUMENTS)} document")
# for doc in DOCUMENTS:
#     print(f"{doc['title']} ({len(doc['content'].split())} words)")

def check_recursive(text:str , max_size:int = 200) -> List[str]:
    paragraphs = [p.strip() for p in text ("\n\n") if p.strip()]
    chunks=[]

    for para in paragraphs:
        words = para.split()
        if len(words) <= max_size:
            chunks.append(para)
        else:
            sentence = para.replace(". " , ".\n").split("\n")
            current , current_len = [],0
            for sent in sentence :
                sent_len = len(sent.split())
                if current_len + sent_len > max_size and current :
                    chunks.append(" ".join(current))
                    current , current_len = [sent] , sent_len
                else:
                    current.append(sent)
                    current_len += sent_len
            if current:
                chunks.append(" ".join(current))        
    return [c for c in chunks if len(c.split()) > 10]            