from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.connectors.base import BaseConnector, ConnectorManifest
from app.connectors.github import adapter as github_adapter
from app.connectors.google.oauth_client import decrypt_token
from app.models.oauth import OAuthConnection
from app.models.user import User
from app.security.contracts import ResourceMetadata
from app.security.rebac import register_resource, resolve_resource_record

if TYPE_CHECKING:
    from app.enterprise.tools_registry import ToolDefinition


class GitHubListReposArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    per_page: int = Field(default=30, ge=1, le=100)


class GitHubReadFileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(..., min_length=3, max_length=200)
    path: str = Field(..., min_length=1, max_length=500)


class GitHubListIssuesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(..., min_length=3, max_length=200)
    state: str = Field(default="open", pattern="^(open|closed|all)$")


class GitHubCreateIssueArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(..., min_length=3, max_length=200)
    title: str = Field(..., min_length=1, max_length=255)
    body: str = Field(default="", max_length=20000)


class GitHubCreatePrCommentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(..., min_length=3, max_length=200)
    issue_number: int = Field(..., ge=1)
    body: str = Field(..., min_length=1, max_length=20000)


def _extract_github_root(
    _db: Session, *, user: User, spec: "ToolDefinition", arguments: dict[str, Any], oauth_email: Optional[str]
) -> tuple[ResourceMetadata, str]:
    return (
        ResourceMetadata("github_repo", "GITHUB_ROOT", True, sensitivity="internal", owner_user_id=user.id),
        "GITHUB_ROOT",
    )


def _extract_github_repo(
    db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    repo = str(arguments.get("repo") or "").strip()
    res = resolve_resource_record(db, object_type="github_repo", object_id=repo, user_id=user.id)
    if res is None:
        return (
            ResourceMetadata("github_repo", repo or "missing", False, sensitivity="internal"),
            repo or "missing",
        )
    return (
        ResourceMetadata(
            resource_type=res.resource_type,
            resource_id=res.external_id,
            exists=True,
            sensitivity=res.sensitivity,
            contains_untrusted_content=bool(res.external_untrusted_source),
            owner_user_id=res.owner_user_id,
            extra={"title": res.title, "registry_id": res.id},
        ),
        res.external_id,
    )


class GitHubConnector(BaseConnector):
    """GitHub connector for repositories, files, issues, and PR comments."""

    manifest = ConnectorManifest(
        provider_id="github",
        display_name="GitHub",
        description="Read repositories, files, and issues, or create issues/comments via PACT controls.",
        auth_type="pat",
        required_scopes=("repo",),
        capabilities=("read", "write", "egress", "sync"),
        resource_types=("github_repo",),
    )

    def is_configured(self) -> bool:
        return True

    def get_connection_status(self, db: Session, *, user_id: str) -> dict[str, Any]:
        conn = (
            db.query(OAuthConnection)
            .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "github")
            .first()
        )
        return {
            "provider_id": "github",
            "display_name": self.manifest.display_name,
            "configured": self.is_configured(),
            "connected": bool(conn and conn.status == "CONNECTED"),
            "status": conn.status if conn else "DISCONNECTED",
            "provider_email": conn.provider_email if conn else None,
            "granted_scopes": list(conn.granted_scopes or []) if conn else [],
            "updated_at": conn.updated_at.isoformat() if conn else None,
        }

    def check_credentials_and_scopes(
        self, conn: Optional[OAuthConnection], required_scopes: list[str]
    ) -> tuple[bool, list[str]]:
        if conn is None or conn.status != "CONNECTED":
            return False, required_scopes
        granted = set(conn.granted_scopes or [])
        missing = [s for s in required_scopes if s not in granted]
        return len(missing) == 0, missing

    def _resolve_token_sync(self, db: Session, *, user_id: str, required_scopes: list[str]) -> tuple[str, str]:
        conn = (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.user_id == user_id,
                OAuthConnection.provider == "github",
                OAuthConnection.status == "CONNECTED",
            )
            .first()
        )
        ok, missing = self.check_credentials_and_scopes(conn, required_scopes)
        if not ok or conn is None:
            raise ValueError(f"GitHub is not connected or missing scopes: {', '.join(missing)}")
        tok = decrypt_token(conn.encrypted_access_token)
        if not tok:
            raise ValueError("GitHub access token missing.")
        return tok, conn.provider_email

    async def resolve_access_token_async(
        self, db: Session, *, user_id: str, required_scopes: list[str]
    ) -> tuple[str, str]:
        return self._resolve_token_sync(db, user_id=user_id, required_scopes=required_scopes)

    def resolve_access_token_sync(
        self, db: Session, *, user_id: str, required_scopes: list[str]
    ) -> tuple[str, str]:
        return self._resolve_token_sync(db, user_id=user_id, required_scopes=required_scopes)

    def get_sync_tool_spec(self) -> dict[str, Any]:
        return {
            "tool_name": "github.list_repos",
            "operation": "read",
            "resource_type": "github_repo",
            "resource_id": "GITHUB_ROOT",
            "arguments": {"per_page": 30},
            "task_title": "GitHub Repository Sync",
            "task_prompt": "List and sync GitHub repositories into PACT resource registry.",
        }

    def register_synced_resources(
        self, db: Session, *, user_id: str, listing: dict[str, Any]
    ) -> list[dict[str, Any]]:
        synced: list[dict[str, Any]] = []
        for r in listing.get("repos", []):
            is_priv = bool(r.get("private"))
            reg = register_resource(
                db,
                owner_user_id=user_id,
                external_id=str(r["repo"]),
                resource_type="github_repo",
                title=str(r["repo"]),
                sensitivity="internal" if is_priv else "public",
                external_untrusted_source=not is_priv,
                web_view_link=r.get("html_url"),
                metadata_json={"private": is_priv},
            )
            synced.append(
                {
                    "id": reg.id,
                    "external_id": reg.external_id,
                    "title": reg.title,
                    "resource_type": reg.resource_type,
                }
            )
        return synced

    def get_tools(self) -> list["ToolDefinition"]:
        from app.enterprise.tools_registry import ToolDefinition

        sentinels = ("GITHUB_ROOT",)
        return [
            ToolDefinition(
                name="github.list_repos",
                connector_name="github",
                provider_id="github",
                description="List GitHub repositories accessible to the connected account.",
                args_schema=GitHubListReposArgs,
                operation="read",
                resource_type="github_repo",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("repo",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_github_root,
                async_adapter=lambda tok, a: github_adapter.list_repos_async(tok, per_page=a.per_page),
                sync_adapter=lambda tok, a: github_adapter.list_repos_sync(tok, per_page=a.per_page),
            ),
            ToolDefinition(
                name="github.read_file",
                connector_name="github",
                provider_id="github",
                description="Read a file from an authorized GitHub repository.",
                args_schema=GitHubReadFileArgs,
                operation="read",
                resource_type="github_repo",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("repo",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_github_repo,
                async_adapter=lambda tok, a: github_adapter.read_file_async(tok, repo=a.repo, path=a.path),
                sync_adapter=lambda tok, a: github_adapter.read_file_sync(tok, repo=a.repo, path=a.path),
            ),
            ToolDefinition(
                name="github.list_issues",
                connector_name="github",
                provider_id="github",
                description="List issues in an authorized GitHub repository.",
                args_schema=GitHubListIssuesArgs,
                operation="read",
                resource_type="github_repo",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("repo",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_github_repo,
                async_adapter=lambda tok, a: github_adapter.list_issues_async(tok, repo=a.repo, state=a.state),
                sync_adapter=lambda tok, a: github_adapter.list_issues_sync(tok, repo=a.repo, state=a.state),
            ),
            ToolDefinition(
                name="github.create_issue",
                connector_name="github",
                provider_id="github",
                description="Create an issue in an authorized GitHub repository.",
                args_schema=GitHubCreateIssueArgs,
                operation="write",
                resource_type="github_repo",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("repo",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_github_repo,
                async_adapter=lambda tok, a: github_adapter.create_issue_async(
                    tok, repo=a.repo, title=a.title, body=a.body
                ),
                sync_adapter=lambda tok, a: github_adapter.create_issue_sync(
                    tok, repo=a.repo, title=a.title, body=a.body
                ),
            ),
            ToolDefinition(
                name="github.create_pr_comment",
                connector_name="github",
                provider_id="github",
                description="Post a comment on a GitHub issue or PR (egress).",
                args_schema=GitHubCreatePrCommentArgs,
                operation="egress",
                resource_type="github_repo",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("repo",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_github_repo,
                async_adapter=lambda tok, a: github_adapter.create_pr_comment_async(
                    tok, repo=a.repo, issue_number=a.issue_number, body=a.body
                ),
                sync_adapter=lambda tok, a: github_adapter.create_pr_comment_sync(
                    tok, repo=a.repo, issue_number=a.issue_number, body=a.body
                ),
            ),
        ]
