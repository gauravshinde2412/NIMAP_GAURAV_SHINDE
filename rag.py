import chromadb
from sentence_transformers import SentenceTransformer

client = chromadb.Client(
    settings=chromadb.config.Settings(persist_directory="./chroma_db")
)
collection = client.create_collection("docs")

model = SentenceTransformer("all-MiniLM-L6-v2")

def index_document(doc_id, text):
    chunks = [text[i:i+300] for i in range(0, len(text), 300)]

    embeddings = model.encode(chunks).tolist()

    for i, chunk in enumerate(chunks):
        collection.add(
            ids=[f"{doc_id}_{i}"],
            embeddings=[embeddings[i]],
            documents=[chunk],
            metadatas=[{"doc_id": doc_id}]
        )

def search(query):
    q_emb = model.encode([query]).tolist()

    results = collection.query(
        query_embeddings=q_emb,
        n_results=20
    )

    docs = results["documents"][0]
    metas = results["metadatas"][0]
    distances = results["distances"][0]

    filtered_docs = []
    filtered_meta = []

    for doc, meta, dist in zip(docs, metas, distances):
        if dist < 1.5:  # threshold (tune this)
            filtered_docs.append(doc)
            filtered_meta.append(meta)

    query_words = set(query.lower().split())

    scored = []

    for doc, meta in zip(filtered_docs, filtered_meta):
        doc_words = set(doc.lower().split())
        score = len(query_words & doc_words)
        scored.append((score, doc, meta))

    scored.sort(reverse=True)

    top_docs = [x[1] for x in scored[:5]]
    top_meta = [x[2] for x in scored[:5]]

    if not filtered_docs:
        return {"message": "No relevant results found"}

    return {
        "documents": top_docs,
        "metadata": top_meta
    }

def delete_document(doc_id):
    ids = collection.get()["ids"]

    delete_ids = [i for i in ids if i.startswith(f"{doc_id}_")]

    if delete_ids:
        collection.delete(ids=delete_ids)


