import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import ForeignKey, String, Text, select, update
from sqlalchemy.orm import Mapped, Session, load_only, mapped_column

from .database import Base, Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectRow(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    inference_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    active_revision_id: Mapped[str | None] = mapped_column(String(36))
    history_tip_revision_id: Mapped[str | None] = mapped_column(String(36))
    active_run_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class RevisionRow(Base):
    __tablename__ = "revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False, index=True)
    parent_revision_id: Mapped[str | None] = mapped_column(ForeignKey("revisions.id"))
    drawing_json: Mapped[str] = mapped_column(Text, nullable=False)
    requirements_json: Mapped[str] = mapped_column(Text, nullable=False)
    history_label: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class RunRow(Base):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False, index=True)
    base_revision_id: Mapped[str] = mapped_column(ForeignKey("revisions.id"), nullable=False)
    resulting_revision_id: Mapped[str | None] = mapped_column(ForeignKey("revisions.id"))
    provider_id: Mapped[str] = mapped_column(String(40), nullable=False)
    model_id: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    issues_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    trace_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class MessageRow(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False, index=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class PlanDraftRow(Base):
    __tablename__ = "plan_drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    inference_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(40), nullable=False)
    model_id: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    messages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    candidate_drawing_json: Mapped[str | None] = mapped_column(Text)
    candidate_requirements_json: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    issues_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Repository:
    def __init__(self, database: Database):
        self.database = database

    def recover_interrupted_runs(self) -> None:
        now = _now()
        with self.database.sessions.begin() as session:
            unfinished = session.scalars(
                select(RunRow).where(RunRow.status.in_(("queued", "running")))
            ).all()
            for run in unfinished:
                run.status = "interrupted"
                run.summary = "Run interrupted when the server stopped."
                run.updated_at = now
            session.execute(
                update(ProjectRow).where(ProjectRow.active_run_id.is_not(None))
                .values(active_run_id=None)
            )
            session.execute(
                update(PlanDraftRow).where(PlanDraftRow.status.in_(("queued", "running")))
                .values(status="interrupted", summary="Plan generation interrupted when the server stopped.",
                        updated_at=now)
            )

    def create_plan_draft(
        self, *, draft_id: str, name: str, inference_policy: str, provider_id: str,
        model_id: str, brief: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            session.add(PlanDraftRow(
                id=draft_id, name=name, inference_policy=inference_policy,
                provider_id=provider_id, model_id=model_id, status="queued",
                messages_json=json.dumps([{"role": "user", "content": brief}], separators=(",", ":")),
                candidate_drawing_json=None, candidate_requirements_json=None,
                summary="", issues_json="[]", created_at=now, updated_at=now,
            ))
        return self.get_plan_draft(draft_id)  # type: ignore[return-value]

    def get_plan_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self.database.sessions() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is None:
                return None
            return self._plan_draft(row)

    @staticmethod
    def _plan_draft(row: PlanDraftRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "inference_policy": row.inference_policy,
            "provider_id": row.provider_id,
            "model_id": row.model_id,
            "status": row.status,
            "messages": json.loads(row.messages_json),
            "candidate_drawing_json": row.candidate_drawing_json,
            "candidate_requirements_json": row.candidate_requirements_json,
            "summary": row.summary,
            "issues": json.loads(row.issues_json),
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def mark_plan_draft_running(self, draft_id: str) -> None:
        with self.database.sessions.begin() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is not None and row.status == "queued":
                row.status = "running"
                row.updated_at = _now()

    def finish_plan_draft(
        self, *, draft_id: str, status: str, summary: str,
        issues: list[dict[str, Any]], drawing_json: str | None = None,
        requirements_json: str | None = None, assistant_message: str | None = None,
    ) -> None:
        with self.database.sessions.begin() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is None or row.status != "running":
                return
            messages = json.loads(row.messages_json)
            if assistant_message:
                messages.append({"role": "assistant", "content": assistant_message})
            row.messages_json = json.dumps(messages, separators=(",", ":"))
            row.status = status
            row.summary = summary
            row.issues_json = json.dumps(issues, separators=(",", ":"))
            row.candidate_drawing_json = drawing_json
            row.candidate_requirements_json = requirements_json
            row.updated_at = _now()

    def mark_plan_draft_accepted(self, draft_id: str) -> None:
        with self.database.sessions.begin() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is None:
                raise LookupError("draft_not_found")
            if row.status != "review_required":
                raise RuntimeError("draft_not_reviewable")
            row.status = "accepted"
            row.updated_at = _now()

    def accept_plan_draft(
        self, *, draft_id: str, project_id: str, revision_id: str,
        drawing_json: str, requirements_json: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            draft = session.get(PlanDraftRow, draft_id)
            if draft is None:
                raise LookupError("draft_not_found")
            if draft.status != "review_required" or not draft.candidate_drawing_json:
                raise RuntimeError("draft_not_reviewable")
            draft.status = "accepted"
            draft.updated_at = now
            session.add(ProjectRow(
                id=project_id, name=draft.name, inference_policy=draft.inference_policy,
                active_revision_id=revision_id, history_tip_revision_id=revision_id,
                active_run_id=None, created_at=now,
            ))
            session.add(RevisionRow(
                id=revision_id, project_id=project_id, parent_revision_id=None,
                drawing_json=drawing_json, requirements_json=requirements_json,
                history_label="Starting plan", created_at=now,
            ))
            session.flush()
            session.add(MessageRow(
                id=str(uuid4()), project_id=project_id, run_id=None, role="assistant",
                content="Accepted the reviewed first-plan candidate as the starting drawing.", created_at=now,
            ))
        return self.get_project(project_id)  # type: ignore[return-value]

    def answer_plan_draft(self, draft_id: str, answer: str) -> dict[str, Any]:
        with self.database.sessions.begin() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is None:
                raise LookupError("draft_not_found")
            if row.status != "needs_clarification":
                raise RuntimeError("draft_not_waiting_for_answer")
            messages = json.loads(row.messages_json)
            if sum(message["role"] == "user" for message in messages) >= 5:
                raise RuntimeError("draft_clarification_limit")
            messages.append({"role": "user", "content": answer})
            row.messages_json = json.dumps(messages, separators=(",", ":"))
            row.status = "queued"
            row.summary = ""
            row.issues_json = "[]"
            row.updated_at = _now()
        return self.get_plan_draft(draft_id)  # type: ignore[return-value]

    def mark_plan_draft_discarded(self, draft_id: str) -> None:
        with self.database.sessions.begin() as session:
            row = session.get(PlanDraftRow, draft_id)
            if row is None:
                raise LookupError("draft_not_found")
            if row.status in ("queued", "running", "accepted"):
                raise RuntimeError("draft_locked")
            row.status = "discarded"
            row.candidate_drawing_json = None
            row.candidate_requirements_json = None
            row.updated_at = _now()

    def create_project(
        self,
        *,
        project_id: str,
        revision_id: str,
        name: str,
        inference_policy: str,
        drawing_json: str,
        requirements_json: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            project = ProjectRow(
                id=project_id, name=name, inference_policy=inference_policy,
                active_revision_id=revision_id, history_tip_revision_id=revision_id,
                active_run_id=None, created_at=now,
            )
            session.add(project)
            session.add(RevisionRow(
                id=revision_id, project_id=project_id, parent_revision_id=None,
                drawing_json=drawing_json, requirements_json=requirements_json,
                history_label="Starting plan", created_at=now,
            ))
        return self.get_project(project_id)  # type: ignore[return-value]

    def list_projects(self) -> list[dict[str, Any]]:
        with self.database.sessions() as session:
            rows = session.scalars(select(ProjectRow).order_by(ProjectRow.created_at)).all()
            return [self._project(row) for row in rows]

    def artifact_inventory(self) -> dict[str, set[str]]:
        with self.database.sessions() as session:
            rows = session.execute(select(RevisionRow.project_id, RevisionRow.id)).all()
            inventory: dict[str, set[str]] = {}
            for project_id, revision_id in rows:
                inventory.setdefault(project_id, set()).add(revision_id)
            return inventory

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.database.sessions() as session:
            row = session.get(ProjectRow, project_id)
            return self._project(row) if row else None

    @staticmethod
    def _project(row: ProjectRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "inference_policy": row.inference_policy,
            "active_revision_id": row.active_revision_id,
            "active_run_id": row.active_run_id,
            "created_at": row.created_at,
        }

    def get_revision(self, revision_id: str, project_id: str | None = None) -> dict[str, Any] | None:
        with self.database.sessions() as session:
            query = select(RevisionRow).where(RevisionRow.id == revision_id)
            if project_id is not None:
                query = query.where(RevisionRow.project_id == project_id)
            row = session.scalar(query)
            if row is None:
                return None
            return {
                "id": row.id,
                "project_id": row.project_id,
                "parent_revision_id": row.parent_revision_id,
                "drawing_json": row.drawing_json,
                "requirements_json": row.requirements_json,
                "created_at": row.created_at,
            }

    def list_revisions(self, project_id: str) -> list[dict[str, Any]]:
        with self.database.sessions() as session:
            rows = session.scalars(
                select(RevisionRow).where(RevisionRow.project_id == project_id)
                .order_by(RevisionRow.created_at)
            ).all()
            return [{
                "id": row.id,
                "project_id": row.project_id,
                "parent_revision_id": row.parent_revision_id,
                "created_at": row.created_at,
            } for row in rows]

    @staticmethod
    def _history_path(session: Session, project: ProjectRow) -> list[RevisionRow]:
        rows = session.scalars(
            select(RevisionRow)
            .options(load_only(
                RevisionRow.id, RevisionRow.parent_revision_id,
                RevisionRow.history_label, RevisionRow.created_at,
            ))
            .where(RevisionRow.project_id == project.id)
        ).all()
        by_id = {row.id: row for row in rows}
        active = project.active_revision_id
        if active is None:
            if rows:
                raise RuntimeError("history_inconsistent")
            return []
        if active not in by_id:
            raise RuntimeError("history_inconsistent")

        tip = project.history_tip_revision_id
        if tip is None:
            children: dict[str, list[str]] = {}
            for row in rows:
                if row.parent_revision_id:
                    children.setdefault(row.parent_revision_id, []).append(row.id)
            descendants = []
            pending = [active]
            seen = set()
            while pending:
                current = pending.pop()
                if current in seen:
                    raise RuntimeError("history_inconsistent")
                seen.add(current)
                descendants.append(by_id[current])
                pending.extend(children.get(current, []))
            leaves = [row for row in descendants if not children.get(row.id)]
            tip = max(leaves, key=lambda row: (row.created_at, row.id)).id

        path: list[RevisionRow] = []
        seen = set()
        while tip is not None:
            if tip in seen or tip not in by_id:
                raise RuntimeError("history_inconsistent")
            seen.add(tip)
            row = by_id[tip]
            path.append(row)
            tip = row.parent_revision_id
        path.reverse()
        if active not in {row.id for row in path}:
            raise RuntimeError("history_inconsistent")
        return path

    def get_history(self, project_id: str) -> dict[str, Any]:
        with self.database.sessions() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            path = self._history_path(session, project)
            ai_ids = set(session.scalars(
                select(RunRow.resulting_revision_id).where(
                    RunRow.project_id == project_id,
                    RunRow.status == "succeeded",
                    RunRow.resulting_revision_id.is_not(None),
                )
            ).all())
            return {
                "current_id": project.active_revision_id,
                "entries": [{
                    "id": row.id,
                    "label": row.history_label or (
                        "Starting plan" if row.parent_revision_id is None
                        else "AI change" if row.id in ai_ids
                        else "Drawing edit"
                    ),
                    "created_at": row.created_at,
                } for row in path],
            }

    def navigate_history(
        self, project_id: str, entry_id: str, base_revision_id: str,
    ) -> dict[str, Any]:
        with self.database.sessions.begin() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            if project.active_run_id is not None:
                raise RuntimeError("run_active")
            if project.active_revision_id != base_revision_id:
                raise RuntimeError("stale_revision")
            path = self._history_path(session, project)
            ids = [row.id for row in path]
            if entry_id not in ids:
                raise RuntimeError("history_changed")
            current, target = ids.index(base_revision_id), ids.index(entry_id)
            if target == current:
                return self.get_project(project_id)  # type: ignore[return-value]
            verb = "Undid" if target < current else "Redid"
            changed = path[target + 1:current + 1] if target < current else path[current + 1:target + 1]
            event = (
                f"{verb}: {changed[0].history_label or 'Drawing edit'}" if len(changed) == 1
                else f"{verb} {len(changed)} changes"
            )
            result = session.execute(
                update(ProjectRow)
                .where(
                    ProjectRow.id == project_id,
                    ProjectRow.active_revision_id == base_revision_id,
                    ProjectRow.history_tip_revision_id == project.history_tip_revision_id,
                    ProjectRow.active_run_id.is_(None),
                )
                .values(active_revision_id=entry_id, history_tip_revision_id=path[-1].id)
            )
            if result.rowcount != 1:
                raise RuntimeError("stale_revision")
            session.add(MessageRow(
                id=str(uuid4()), project_id=project_id, run_id=None,
                role="assistant", content=event, created_at=_now(),
            ))
        return self.get_project(project_id)  # type: ignore[return-value]

    def set_inference_policy(self, project_id: str, policy: str) -> dict[str, Any]:
        with self.database.sessions.begin() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            if project.active_run_id is not None:
                raise RuntimeError("run_active")
            if project.inference_policy != policy:
                project.inference_policy = policy
                session.add(MessageRow(
                    id=str(uuid4()), project_id=project_id, run_id=None, role="assistant",
                    content=(
                        "Cloud models allowed for this project: prompts and drawing data sent to a "
                        "cloud model leave this device." if policy == "CLOUD_ALLOWED"
                        else "Switched to local only: project data stays on this device."
                    ),
                    created_at=_now(),
                ))
        return self.get_project(project_id)  # type: ignore[return-value]

    def list_messages(self, project_id: str) -> list[dict[str, str | None]]:
        with self.database.sessions() as session:
            rows = session.scalars(
                select(MessageRow).where(MessageRow.project_id == project_id)
                .order_by(MessageRow.created_at, MessageRow.id)
            ).all()
            return [{
                "id": row.id,
                "run_id": row.run_id,
                "role": row.role,
                "content": row.content,
                "created_at": row.created_at,
            } for row in rows]

    def start_run(
        self,
        *,
        run_id: str,
        project_id: str,
        base_revision_id: str,
        provider_id: str,
        model_id: str,
        prompt: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            base = session.scalar(select(RevisionRow).where(
                RevisionRow.id == base_revision_id,
                RevisionRow.project_id == project_id,
            ))
            if base is None:
                raise LookupError("revision_not_found")
            if project.active_run_id is not None:
                raise RuntimeError("run_active")
            if project.active_revision_id != base_revision_id:
                raise RuntimeError("stale_revision")
            acquired = session.execute(
                update(ProjectRow)
                .where(
                    ProjectRow.id == project_id,
                    ProjectRow.active_revision_id == base_revision_id,
                    ProjectRow.active_run_id.is_(None),
                )
                .values(active_run_id=run_id)
            )
            if acquired.rowcount != 1:
                raise RuntimeError("run_conflict")
            session.add(RunRow(
                id=run_id, project_id=project_id, base_revision_id=base_revision_id,
                resulting_revision_id=None, provider_id=provider_id, model_id=model_id,
                status="queued", summary="", issues_json="[]", trace_json="[]",
                created_at=now, updated_at=now,
            ))
            session.flush()
            session.add(MessageRow(
                id=str(uuid4()),
                project_id=project_id, run_id=run_id, role="user",
                content=prompt, created_at=now,
            ))
            drawing_json = base.drawing_json
            requirements_json = base.requirements_json
        return {
            "id": run_id,
            "project_id": project_id,
            "base_revision_id": base_revision_id,
            "provider_id": provider_id,
            "model_id": model_id,
            "status": "queued",
            "drawing_json": drawing_json,
            "requirements_json": requirements_json,
        }

    def mark_run_running(self, run_id: str) -> None:
        with self.database.sessions.begin() as session:
            row = session.get(RunRow, run_id)
            if row is not None and row.status == "queued":
                row.status = "running"
                row.updated_at = _now()

    def finish_run(
        self,
        *,
        run_id: str,
        status: str,
        summary: str,
        issues: list[dict[str, Any]],
        revision_id: str,
        drawing_json: str,
        requirements_json: str,
        trace: list[dict[str, Any]] | None = None,
    ) -> None:
        now = _now()
        with self.database.sessions.begin() as session:
            run = session.get(RunRow, run_id)
            if run is None or run.status not in ("queued", "running"):
                return
            project = session.get(ProjectRow, run.project_id)
            if project is None or project.active_run_id != run_id:
                raise RuntimeError("run_lock_lost")
            run.status = status
            run.summary = summary
            run.issues_json = json.dumps(issues, separators=(",", ":"))
            run.trace_json = json.dumps(trace or [], separators=(",", ":"))
            run.updated_at = now
            if status == "succeeded":
                prompt = session.scalar(
                    select(MessageRow.content).where(
                        MessageRow.run_id == run_id, MessageRow.role == "user",
                    )
                )
                request = " ".join(prompt.splitlines()[0].split())[:120] if prompt else ""
                session.add(RevisionRow(
                    id=revision_id, project_id=run.project_id,
                    parent_revision_id=run.base_revision_id, drawing_json=drawing_json,
                    requirements_json=requirements_json,
                    history_label=f"AI: {request}" if request else "AI change", created_at=now,
                ))
                run.resulting_revision_id = revision_id
                project.active_revision_id = revision_id
                project.history_tip_revision_id = revision_id
            project.active_run_id = None
            session.add(MessageRow(
                id=str(uuid4()),
                project_id=run.project_id, run_id=run_id, role="assistant",
                content=summary, created_at=now,
            ))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.database.sessions() as session:
            row = session.get(RunRow, run_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "project_id": row.project_id,
                "base_revision_id": row.base_revision_id,
                "resulting_revision_id": row.resulting_revision_id,
                "provider_id": row.provider_id,
                "model_id": row.model_id,
                "status": row.status,
                "summary": row.summary,
                "issues": json.loads(row.issues_json),
                "trace": json.loads(row.trace_json or "[]"),
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }

    def restore_revision(
        self, project_id: str, revision_id: str, base_revision_id: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            if session.scalar(select(RevisionRow.id).where(
                RevisionRow.id == revision_id, RevisionRow.project_id == project_id,
            )) is None:
                raise LookupError("revision_not_found")
            ordered = session.scalars(
                select(RevisionRow.id).where(RevisionRow.project_id == project_id)
                .order_by(RevisionRow.created_at)
            ).all()
            label = f"Revision {ordered.index(revision_id) + 1:02d}"
            if project.active_run_id is not None:
                raise RuntimeError("run_active")
            if project.active_revision_id != base_revision_id:
                raise RuntimeError("stale_revision")
            path = self._history_path(session, project)
            tip = path[-1].id if revision_id in {row.id for row in path} else revision_id
            result = session.execute(
                update(ProjectRow)
                .where(
                    ProjectRow.id == project_id,
                    ProjectRow.active_revision_id == base_revision_id,
                    ProjectRow.history_tip_revision_id == project.history_tip_revision_id,
                    ProjectRow.active_run_id.is_(None),
                )
                .values(active_revision_id=revision_id, history_tip_revision_id=tip)
            )
            if result.rowcount != 1:
                raise RuntimeError("restore_conflict")
            session.add(MessageRow(
                id=str(uuid4()), project_id=project_id, run_id=None,
                role="assistant", content=f"Restored {label} as the active revision.", created_at=now,
            ))
        return self.get_project(project_id)  # type: ignore[return-value]

    def commit_manual_revision(
        self, *, project_id: str, base_revision_id: str, revision_id: str,
        drawing_json: str, requirements_json: str, summary: str, history_label: str,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.sessions.begin() as session:
            project = session.get(ProjectRow, project_id)
            if project is None:
                raise LookupError("project_not_found")
            if project.active_run_id is not None:
                raise RuntimeError("run_active")
            if project.active_revision_id != base_revision_id:
                raise RuntimeError("stale_revision")
            updated = session.execute(
                update(ProjectRow)
                .where(
                    ProjectRow.id == project_id,
                    ProjectRow.active_revision_id == base_revision_id,
                    ProjectRow.active_run_id.is_(None),
                )
                .values(active_revision_id=revision_id, history_tip_revision_id=revision_id)
            )
            if updated.rowcount != 1:
                raise RuntimeError("stale_revision")
            session.add(RevisionRow(
                id=revision_id, project_id=project_id,
                parent_revision_id=base_revision_id,
                drawing_json=drawing_json, requirements_json=requirements_json,
                history_label=history_label, created_at=now,
            ))
            session.add(MessageRow(
                id=str(uuid4()), project_id=project_id, run_id=None,
                role="assistant", content=summary, created_at=now,
            ))
        return self.get_project(project_id)  # type: ignore[return-value]
