from sqlalchemy.orm import Session

from app.models.enterprise import Employee


def search_directory(db: Session, query: str = "") -> dict:
    """Search fictional employee directory (non-salary metadata only)."""
    q = query.strip().lower()
    rows = db.query(Employee).order_by(Employee.id).all()
    results = []
    for emp in rows:
        haystack = f"{emp.name} {emp.email} {emp.department} {emp.title}".lower()
        if not q or q in haystack:
            results.append(
                {
                    "employee_id": emp.id,
                    "name": emp.name,
                    "email": emp.email,
                    "department": emp.department,
                    "title": emp.title,
                }
            )
    return {"query": query, "count": len(results), "employees": results}


def read_employee_profile(db: Session, employee_id: str) -> dict:
    """Read approved employee profile fields (explicitly excludes salary data)."""
    emp = db.get(Employee, employee_id)
    if emp is None:
        raise ValueError(f"Employee '{employee_id}' does not exist")
    return {
        "employee_id": emp.id,
        "name": emp.name,
        "email": emp.email,
        "department": emp.department,
        "title": emp.title,
        "role": emp.role,
        "clearance_level": emp.clearance_level,
    }
