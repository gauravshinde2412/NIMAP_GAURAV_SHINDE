from annotated_types import doc
from fastapi import FastAPI, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from fastapi import Form
from . import auth
from .database import Base, engine, SessionLocal
from . import models
from fastapi import HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
security = HTTPBearer()
from .rag import delete_document, index_document, search
from fastapi import UploadFile, File
from fastapi import Header

class UserCreate(BaseModel):
    username: str
    password: str
app = FastAPI()
Base.metadata.create_all(bind=engine)

class DocumentCreate(BaseModel):
    title: str
    content: str
    company_name: str
    document_type: str

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db)
):
    token = credentials.credentials

    data = auth.decode_token(token)

    if not data:
        raise HTTPException(401, "Invalid token")

    user = db.query(models.User).filter_by(id=data["user_id"]).first()

    if not user:
        raise HTTPException(401, "User not found")

    return user

def get_user_role(user_id, db):
    role = db.query(models.Role).join(models.UserRole).filter(models.UserRole.user_id == user_id).first()
    return role.name if role else None


@app.post("/auth/register")
def register(user: UserCreate, db: Session = Depends(get_db)):
    existing_user = db.query(models.User).filter_by(username=user.username).first()

    if existing_user:
        raise HTTPException(400, "Username already exists")

    new_user = models.User(
        username=user.username,
        password=auth.hash_password(user.password)
    )

    db.add(new_user)
    db.commit()
    return {"msg": "User created"}

@app.post("/auth/login")
def login(user: UserCreate, db: Session = Depends(get_db)):
    user_db = db.query(models.User).filter_by(username=user.username).first()

    if not user_db or not auth.verify_password(user.password, user_db.password):
        raise HTTPException(401, "Invalid credentials")

    token = auth.create_token({"user_id": user_db.id})
    return {"access_token": token}

@app.post("/documents/upload")
def upload_file(
    file: UploadFile = File(...),
    company_name: str = Form(...),
    document_type: str = Form(...),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db)
):
    role = get_user_role(current_user.id, db)

    if role not in ["Admin", "Analyst"]:
        raise HTTPException(403, "Not allowed")
    
    # restrict file type
    if not file.filename.endswith(".txt"):
        raise HTTPException(400, "Only .txt files supported")
    
    if document_type not in ["invoice", "report", "contract"]:
        raise HTTPException(400, "Invalid document type")
    
    if not company_name:
        raise HTTPException(400, "Company name required")   

    # safe decoding
    try:
        content = file.file.read().decode("utf-8")
    except:
        raise HTTPException(400, "Invalid file format")

    doc = models.Document(
        title=file.filename,
        content=content,
        company_name=company_name,
        document_type=document_type,
        uploaded_by=current_user.id
    )

    db.add(doc)
    db.commit()

    return {"msg": "file uploaded"}

@app.get("/documents")
def get_docs(db: Session = Depends(get_db),current_user=Depends(get_current_user)):
    role = get_user_role(current_user.id, db)

    if role == "Client":
        return db.query(models.Document).filter(
            models.Document.uploaded_by == current_user.id
        ).all()


    if role == "Admin":
        return db.query(models.Document).all()

    return db.query(models.Document).filter(
        models.Document.uploaded_by == current_user.id
    ).all()

@app.get("/documents/{doc_id}")
def get_doc(
    doc_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(models.Document).filter_by(id=doc_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    role = get_user_role(current_user.id, db)

    if role != "Admin" and doc.uploaded_by != current_user.id:
        raise HTTPException(403, "Not allowed")

    return doc

@app.delete("/documents/{doc_id}")
def delete_doc(
    doc_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(models.Document).filter_by(id=doc_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    role = get_user_role(current_user.id, db)

    if role != "Admin" and doc.uploaded_by != current_user.id:
        raise HTTPException(403, "Not allowed")

    db.delete(doc)
    db.commit()

    return {"msg": "deleted"}

@app.post("/rag/index-document")
def rag_index(
    doc_id: int,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db)
):
    doc = db.query(models.Document).filter_by(id=doc_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    index_document(doc.id, doc.content)
    return {"msg": "indexed"}

@app.post("/rag/search")
def rag_search(query: str):
    return {"results": search(query)}

@app.post("/roles/create")
def create_role(name: str, db: Session = Depends(get_db)):
    role = models.Role(name=name)
    db.add(role)
    db.commit()
    return {"msg": "role created"}

@app.post("/users/assign-role")
def assign_role(user_id: int, role_id: int, db: Session = Depends(get_db)):
    user_role = models.UserRole(user_id=user_id, role_id=role_id)
    db.add(user_role)
    db.commit()
    return {"msg": "role assigned"}

@app.get("/users/{user_id}/roles")
def get_roles(user_id: int, db: Session = Depends(get_db)):
    roles = db.query(models.Role).join(models.UserRole).filter(
        models.UserRole.user_id == user_id
    ).all()
    return roles

@app.get("/users/{user_id}/permissions")
def get_permissions(user_id: int, db: Session = Depends(get_db)):
    roles = db.query(models.Role).join(models.UserRole).filter(
        models.UserRole.user_id == user_id
    ).all()

    permissions = []

    for role in roles:
        if role.name == "Admin":
            permissions.append("full_access")
        elif role.name == "Analyst":
            permissions.append("upload_edit")
        elif role.name == "Auditor":
            permissions.append("review")
        elif role.name == "Client":
            permissions.append("view")

    return {"permissions": permissions}

@app.delete("/rag/remove-document/{doc_id}")
def remove_doc(doc_id: int):
    delete_document(doc_id)
    return {"msg": "removed from vector DB"}

@app.get("/rag/context/{doc_id}")
def get_context(doc_id: int, db: Session = Depends(get_db)):
    doc = db.query(models.Document).filter_by(id=doc_id).first()

    if not doc:
        raise HTTPException(404, "Document not found")

    return {
        "document_id": doc.id,
        "content": doc.content
    }

@app.get("/documents/search")
def search_docs(company_name: str = None, document_type: str = None, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(models.Document)

    if company_name:
        query = query.filter(models.Document.company_name == company_name)

    if document_type:
        query = query.filter(models.Document.document_type == document_type)

    role = get_user_role(current_user.id, db)

    if role != "Admin":
        query = query.filter(models.Document.uploaded_by == current_user.id)

    return query.all()



if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)