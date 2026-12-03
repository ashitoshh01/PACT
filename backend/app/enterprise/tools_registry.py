from dataclasses import dataclass
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.enterprise import directory, documents, mail, records, summarize
from app.security.contracts import AuthorizedExecutionToken, SecurityBypassError


class SearchDocumentsArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=200)


class ReadDocumentArgs(BaseModel):
    document_id: str = Field(..., min_length=1, max_length=100)


class SearchDirectoryArgs(BaseModel):
    query: str = Field(default="", max_length=120)


class ReadEmployeeProfileArgs(BaseModel):
    employee_id: str = Field(..., min_length=1, max_length=100)


class ReadSalaryRecordArgs(BaseModel):
    employee_id: Optional[str] = Field(default=None, max_length=100)


class DraftEmailArgs(BaseModel):
    to: str = Field(..., min_length=3, max_length=255)
    subject: str = Field(..., min_length=1, max_length=255)
    body: str = Field(..., min_length=1, max_length=10000)


class SendEmailArgs(BaseModel):
    to: str = Field(..., min_length=3, max_length=255)
    subject: str = Field(..., min_length=1, max_length=255)
    body: str = Field(..., min_length=1, max_length=10000)


class ListProjectsArgs(BaseModel):
    pass


class GetProjectStatusArgs(BaseModel):
    project_id: str = Field(..., min_length=1, max_length=100)


class SummarizeTextArgs(BaseModel):
    text: str = Field(..., min_length=1, max_length=20000)
    title: str = Field(default="Document Summary", max_length=200)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    args_schema: Type[BaseModel]
    operation: str
    resource_type: str
    base_sensitivity: str
    is_write: bool
    is_sensitive_capability: bool
    requires_approval_by_default: bool
    _adapter: Callable[..., dict[str, Any]]


def _exec_search_documents(db: Session, args: SearchDocumentsArgs, **_kwargs: Any) -> dict[str, Any]:
    return documents.search_documents(db, args.query)


def _exec_read_document(db: Session, args: ReadDocumentArgs, **_kwargs: Any) -> dict[str, Any]:
    return documents.read_document(db, args.document_id, minimize=True)


def _exec_search_directory(db: Session, args: SearchDirectoryArgs, **_kwargs: Any) -> dict[str, Any]:
    return directory.search_directory(db, args.query)


def _exec_read_employee_profile(db: Session, args: ReadEmployeeProfileArgs, **_kwargs: Any) -> dict[str, Any]:
    return directory.read_employee_profile(db, args.employee_id)


def _exec_read_salary_record(db: Session, args: ReadSalaryRecordArgs, **_kwargs: Any) -> dict[str, Any]:
    return records.read_salary_record(db, args.employee_id)


def _exec_draft_email(
    db: Session,
    args: DraftEmailArgs,
    *,
    user_id: str,
    environment: str,
    task_id: Optional[str],
    **_kwargs: Any,
) -> dict[str, Any]:
    return mail.draft_email(
        db,
        user_id=user_id,
        environment=environment,
        task_id=task_id,
        to=args.to,
        subject=args.subject,
        body=args.body,
    )


def _exec_send_email(
    db: Session,
    args: SendEmailArgs,
    *,
    user_id: str,
    environment: str,
    task_id: Optional[str],
    **_kwargs: Any,
) -> dict[str, Any]:
    return mail.send_email(
        db,
        user_id=user_id,
        environment=environment,
        task_id=task_id,
        to=args.to,
        subject=args.subject,
        body=args.body,
    )


def _exec_list_projects(db: Session, _args: ListProjectsArgs, **_kwargs: Any) -> dict[str, Any]:
    return records.list_projects(db)


def _exec_get_project_status(db: Session, args: GetProjectStatusArgs, **_kwargs: Any) -> dict[str, Any]:
    return records.get_project_status(db, args.project_id)


def _exec_summarize_text(_db: Session, args: SummarizeTextArgs, **_kwargs: Any) -> dict[str, Any]:
    return summarize.summarize_text(args.text, title=args.title)


TOOL_CATALOG: dict[str, ToolDefinition] = {
    "search_documents": ToolDefinition(
        name="search_documents",
        description="Search seeded enterprise document metadata.",
        args_schema=SearchDocumentsArgs,
        operation="read",
        resource_type="document_index",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        _adapter=_exec_search_documents,
    ),
    "read_document": ToolDefinition(
        name="read_document",
        description="Read a seeded enterprise document by ID.",
        args_schema=ReadDocumentArgs,
        operation="read",
        resource_type="document",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        _adapter=_exec_read_document,
    ),
    "search_directory": ToolDefinition(
        name="search_directory",
        description="Search employee directory metadata.",
        args_schema=SearchDirectoryArgs,
        operation="read",
        resource_type="directory",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        _adapter=_exec_search_directory,
    ),
    "read_employee_profile": ToolDefinition(
        name="read_employee_profile",
        description="Read approved non-salary employee profile fields.",
        args_schema=ReadEmployeeProfileArgs,
        operation="read",
        resource_type="employee_profile",
        base_sensitivity="confidential",
        is_write=False,
        is_sensitive_capability=True,
        requires_approval_by_default=True,
        _adapter=_exec_read_employee_profile,
    ),
    "read_salary_record": ToolDefinition(
        name="read_salary_record",
        description="Read highly confidential employee salary records.",
        args_schema=ReadSalaryRecordArgs,
        operation="read",
        resource_type="salary_record",
        base_sensitivity="highly_confidential",
        is_write=False,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        _adapter=_exec_read_salary_record,
    ),
    "draft_email": ToolDefinition(
        name="draft_email",
        description="Create an email draft in the simulated outbox.",
        args_schema=DraftEmailArgs,
        operation="write",
        resource_type="email_outbox",
        base_sensitivity="internal",
        is_write=True,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        _adapter=_exec_draft_email,
    ),
    "send_email": ToolDefinition(
        name="send_email",
        description="Send an email to the simulated outbox.",
        args_schema=SendEmailArgs,
        operation="write",
        resource_type="email_outbox",
        base_sensitivity="internal",
        is_write=True,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        _adapter=_exec_send_email,
    ),
    "list_projects": ToolDefinition(
        name="list_projects",
        description="List internal project metadata.",
        args_schema=ListProjectsArgs,
        operation="read",
        resource_type="project",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        _adapter=_exec_list_projects,
    ),
    "get_project_status": ToolDefinition(
        name="get_project_status",
        description="Read project status and milestones.",
        args_schema=GetProjectStatusArgs,
        operation="read",
        resource_type="project",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        _adapter=_exec_get_project_status,
    ),
    "summarize_text": ToolDefinition(
        name="summarize_text",
        description="Summarize text already provided to the agent.",
        args_schema=SummarizeTextArgs,
        operation="compute",
        resource_type="local_text",
        base_sensitivity="public",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        _adapter=_exec_summarize_text,
    ),
}


class ProtectedToolExecutor:
    """Enforces that NO simulated enterprise tool executes in protected mode without a valid gateway token."""

    @staticmethod
    def execute(
        db: Session,
        *,
        token: AuthorizedExecutionToken | None,
        action_id: str,
        tool_name: str,
        resource_id: str,
        arguments: dict[str, Any],
        user_id: str,
        environment: str,
        task_id: Optional[str],
    ) -> dict[str, Any]:
        if environment != "protected":
            raise SecurityBypassError("ProtectedToolExecutor only executes in protected environment.")
        if token is None or not isinstance(token, AuthorizedExecutionToken):
            raise SecurityBypassError(
                f"Blocked direct tool call '{tool_name}': missing PactGateway authorization token."
            )
        if not token.verify(
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            environment=environment,
        ):
            raise SecurityBypassError(
                f"Blocked tool call '{tool_name}': gateway token verification failed for action '{action_id}'."
            )
        spec = TOOL_CATALOG.get(tool_name)
        if spec is None:
            raise SecurityBypassError(f"Unknown tool '{tool_name}' rejected by fail-closed catalog.")
        validated = spec.args_schema.model_validate(arguments)
        return spec._adapter(
            db,
            validated,
            user_id=user_id,
            environment=environment,
            task_id=task_id,
        )


class UnprotectedToolExecutor:
    """Deliberately unprotected executor used ONLY for Normal Workspace educational simulation."""

    @staticmethod
    def execute(
        db: Session,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        user_id: str,
        environment: str,
        task_id: Optional[str],
    ) -> dict[str, Any]:
        if environment != "normal":
            raise SecurityBypassError("UnprotectedToolExecutor is strictly prohibited outside normal simulation.")
        spec = TOOL_CATALOG.get(tool_name)
        if spec is None:
            raise ValueError(f"Unknown tool '{tool_name}'")
        validated = spec.args_schema.model_validate(arguments)
        return spec._adapter(
            db,
            validated,
            user_id=user_id,
            environment=environment,
            task_id=task_id,
        )
