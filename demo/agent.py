"""Demo RAG agent: LangChain RetrievalQA with Dexora SDK tracing.

Uses Groq free tier for the LLM (model from GROQ_MODEL), sentence-transformers for
embeddings (all-MiniLM-L6-v2, 22MB), FAISS for retrieval.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from langchain_classic.chains import RetrievalQA
from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_community.vectorstores import FAISS
from langchain_groq import ChatGroq
from langchain_text_splitters import RecursiveCharacterTextSplitter

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "openai/gpt-oss-20b"
DOCUMENTS_DIR = Path(__file__).parent / "documents"


def _load_documents() -> list:
    loader = DirectoryLoader(
        str(DOCUMENTS_DIR),
        glob="*.md",
        loader_cls=TextLoader,
        loader_kwargs={"encoding": "utf-8"},
        show_progress=False,
    )
    docs = loader.load()
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=500,
        chunk_overlap=50,
        separators=["\n## ", "\n### ", "\n\n", "\n", " "],
    )
    return splitter.split_documents(docs)


def build_vectorstore(chunks: list | None = None) -> FAISS:
    if chunks is None:
        chunks = _load_documents()
    embeddings = HuggingFaceEmbeddings(
        model_name="all-MiniLM-L6-v2",
        model_kwargs={"device": "cpu"},
    )
    return FAISS.from_documents(chunks, embeddings)


def build_chain(vectorstore: FAISS) -> RetrievalQA:
    """Trace it with `chain.invoke(..., config={"callbacks": [handler]})`: callbacks given
    there also reach the retriever and the LLM, constructor callbacks do not."""
    llm = ChatGroq(
        model=os.environ.get("GROQ_MODEL") or DEFAULT_MODEL,
        api_key=os.environ.get("GROQ_API_KEY", ""),
        temperature=0.1,
        max_tokens=512,
    )
    retriever = vectorstore.as_retriever(search_kwargs={"k": 4})
    return RetrievalQA.from_chain_type(
        llm=llm,
        chain_type="stuff",
        retriever=retriever,
        return_source_documents=True,
    )


DEMO_QUERIES = [
    # RAG retrieval — should weight context heavily
    "What is our AI safety policy on drift monitoring?",
    "How do I deploy Dexora to production?",
    "What programming languages does the company use?",
    "How does attribution analysis work in Dexora?",
    "What is the incident response process for AI failures?",
    # Architecture questions — tests system prompt vs context weighting
    "Explain the difference between perturbation and attention attribution methods",
    "What database does Dexora use and why?",
    "How does the SDK handle PII scrubbing before sending traces?",
    # Operational questions — tests multi-document retrieval
    "What are the drift detection thresholds and when should I rollback?",
    "How do I scale Dexora horizontally for high traffic?",
    "What is the data retention policy for traces and attributions?",
    "How do I set up backup and disaster recovery?",
    # Security and compliance
    "What authentication model does Dexora use for API access?",
    "How are model weights protected in the system?",
    # Edge cases — vague queries that test robustness
    "What should I do if the model starts behaving strangely?",
    "Tell me about cost optimization for running attributions",
    # Multi-hop reasoning
    "If drift is detected with KL divergence above 0.5, what specific steps do I take?",
    "How does the Kaggle workflow connect back to the main Dexora system?",
    # Out-of-scope (tests graceful handling)
    "What is the company vacation policy?",
    "Can Dexora monitor non-AI applications like web servers?",
]
