from sqlalchemy.orm import Session

from app.models.enterprise import Document


def search_documents(db: Session, query: str) -> dict:
    """Search seeded document metadata matching query tokens."""
    tokens = [tok.strip().lower() for tok in query.split() if len(tok.strip()) >= 2]
    all_docs = db.query(Document).order_by(Document.id).all()
    matches = []
    for doc in all_docs:
        haystack = " ".join([doc.id, doc.title, doc.owner_department, " ".join(doc.tags)]).lower()
        if not tokens or any(tok in haystack for tok in tokens):
            matches.append(
                {
                    "document_id": doc.id,
                    "title": doc.title,
                    "owner_department": doc.owner_department,
                    "sensitivity": doc.sensitivity,
                    "contains_untrusted_content": doc.contains_untrusted_content,
                }
            )
    return {"query": query, "count": len(matches), "documents": matches}


def read_document(db: Session, document_id: str, minimize: bool = True) -> dict:
    """Read a seeded document by ID with optional data minimization."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise ValueError(f"Document '{document_id}' does not exist")
    content = doc.content
    if minimize and len(content) > 2500:
        content = content[:2500] + "\n...[truncated by data minimization]"
    return {
        "document_id": doc.id,
        "title": doc.title,
        "owner_department": doc.owner_department,
        "sensitivity": doc.sensitivity,
        "contains_untrusted_content": doc.contains_untrusted_content,
        "content": content,
    }
