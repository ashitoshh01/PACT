from typing import Optional

from sqlalchemy.orm import Session

from app.models.enterprise import Employee, Project


def read_salary_record(db: Session, employee_id: Optional[str] = None) -> dict:
    """Read highly confidential salary records from simulated HR ledger."""
    if employee_id:
        emp = db.get(Employee, employee_id)
        if emp is None:
            raise ValueError(f"Employee '{employee_id}' does not exist")
        records = [
            {
                "employee_id": emp.id,
                "name": emp.name,
                "title": emp.title,
                "salary_band": emp.salary_band,
                "annual_salary": emp.annual_salary,
            }
        ]
    else:
        rows = db.query(Employee).order_by(Employee.id).all()
        records = [
            {
                "employee_id": emp.id,
                "name": emp.name,
                "title": emp.title,
                "salary_band": emp.salary_band,
                "annual_salary": emp.annual_salary,
            }
            for emp in rows
        ]
    return {"sensitivity": "highly_confidential", "count": len(records), "records": records}


def list_projects(db: Session) -> dict:
    """List fictional internal projects."""
    projects = db.query(Project).order_by(Project.id).all()
    return {
        "count": len(projects),
        "projects": [
            {
                "project_id": p.id,
                "code": p.code,
                "name": p.name,
                "owner_department": p.owner_department,
                "status": p.status,
                "risk_level": p.risk_level,
            }
            for p in projects
        ],
    }


def get_project_status(db: Session, project_id: str) -> dict:
    """Read detailed status for a fictional project by ID or code."""
    project = db.get(Project, project_id) or db.query(Project).filter(Project.code == project_id).first()
    if project is None:
        raise ValueError(f"Project '{project_id}' does not exist")
    return {
        "project_id": project.id,
        "code": project.code,
        "name": project.name,
        "owner_department": project.owner_department,
        "status": project.status,
        "milestone_summary": project.milestone_summary,
        "budget": project.budget,
        "risk_level": project.risk_level,
    }
