from __future__ import annotations



import json

import re

from typing import Any



from app.core.logging import get_logger

from app.infrastructure.llm_gateway import get_llm_gateway
from app.observability.usage_context import OP_WORK_ENRICH, usage_scope



logger = get_logger(__name__)



_FILE_PATH_RE = re.compile(

    r"(?:^|[\s`'\"(])([\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|cs|kt|swift|cpp|c|h))\b",

    re.IGNORECASE,

)

_DECISION_RE = re.compile(

    r"\b(we (?:will|won't|should|decided|agreed)|do not change|use existing|no db migration)\b[^.\n]*",

    re.IGNORECASE,

)

_CONSTRAINT_RE = re.compile(

    r"\b(must|shall|required|cannot|can't|do not|don't|never|only|limit|max|min)\b[^.\n]{0,120}",

    re.IGNORECASE,

)

_AC_SECTION_RE = re.compile(

    r"(?:acceptance criteria|done when|definition of done)\s*:?\s*\n([\s\S]*?)(?:\n\n|\Z)",

    re.IGNORECASE,

)

_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.+)$", re.MULTILINE)

_NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+(.+)$", re.MULTILINE)

_QUESTION_RE = re.compile(r"\?\s*$|^(?:how|what|why|when|where|who|should we)\b", re.IGNORECASE | re.MULTILINE)





def _extract_bullets(text: str) -> list[str]:

    items = _BULLET_RE.findall(text) + _NUMBERED_RE.findall(text)

    return [item.strip() for item in items if item.strip()]





def _extract_requirements(text: str) -> list[str]:

    match = _AC_SECTION_RE.search(text or "")

    if match:

        return _extract_bullets(match.group(1))

    bullets = _extract_bullets(text or "")

    return bullets[:10]





def _extract_decisions(text: str) -> list[str]:

    return [m.group(0).strip() for m in _DECISION_RE.finditer(text or "")][:10]





def _extract_constraints(text: str) -> list[str]:

    return [m.group(0).strip() for m in _CONSTRAINT_RE.finditer(text or "")][:10]





def _extract_open_questions(text: str) -> list[str]:

    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]

    return [line for line in lines if _QUESTION_RE.search(line)][:8]





def _extract_file_mentions(text: str) -> list[str]:

    return list(dict.fromkeys(_FILE_PATH_RE.findall(text or "")))





def _infer_intent_type(title: str, body: str, metadata: dict[str, Any]) -> str:

    combined = f"{title} {body}".lower()

    issue_type = str(metadata.get("issue_type") or "").lower()

    if "bug" in issue_type or "fix" in combined or "error" in combined:

        return "bug"

    if "refactor" in combined or "cleanup" in combined:

        return "refactor"

    if "spike" in combined or "investigate" in combined or "research" in combined:

        return "spike"

    return "feature"





class WorkEnricher:

    async def enrich(

        self,

        *,

        title: str | None,

        body_raw: str | None,

        metadata_json: dict[str, Any] | None,

        comments: list[str] | None = None,

    ) -> dict[str, Any]:

        title = title or ""

        body = body_raw or ""

        metadata = metadata_json or {}

        comment_text = "\n".join(comments or [])
        external_doc_text = "\n".join(
            doc.get("body_text") or doc.get("title") or ""
            for doc in (metadata.get("external_docs") or [])
            if isinstance(doc, dict)
        )
        combined = "\n".join([title, body, comment_text, external_doc_text])



        derived: dict[str, Any] = {

            "requirements": _extract_requirements(combined),

            "decisions": _extract_decisions(combined),

            "constraints": _extract_constraints(combined),

            "entities_mentioned": _extract_file_mentions(combined),

            "open_questions": _extract_open_questions(combined),

            "intent_type": _infer_intent_type(title, body, metadata),

            "scope_boundaries": {"in": [], "out": []},

            "comment_count": len(comments or []),

            "external_doc_count": len(metadata.get("external_docs") or []),

        }



        for req in derived["requirements"][:5]:

            derived["scope_boundaries"]["in"].append(req)



        for decision in derived["decisions"]:

            lower = decision.lower()

            if "do not" in lower or "don't" in lower or "no " in lower:

                derived["scope_boundaries"]["out"].append(decision)



        if len(body.split()) < 20 and not derived["requirements"] and not comment_text:

            derived["thin_ticket"] = True

        elif len(body.split()) < 20 and (derived["requirements"] or comment_text):

            derived["thin_ticket"] = True

            derived["thin_ticket_mitigated_by_comments"] = bool(comment_text)



        gateway = get_llm_gateway()
        should_llm = gateway.is_configured() and (
            derived.get("thin_ticket")
            or len(combined.split()) > 300
            or (comments and len(comments) >= 2)
        )

        if should_llm:

            llm_derived = await self._llm_enrich(

                title=title, body=body, metadata=metadata, comments=comments or []

            )

            if llm_derived:

                for key in ("requirements", "decisions", "constraints", "open_questions"):

                    if llm_derived.get(key):

                        existing = set(derived.get(key) or [])

                        merged = list(existing)

                        for val in llm_derived[key]:

                            if val not in existing:

                                merged.append(val)

                        derived[key] = merged[:12]

                if llm_derived.get("intent_type"):

                    derived["intent_type"] = llm_derived["intent_type"]



        return derived



    async def _llm_enrich(

        self,

        *,

        title: str,

        body: str,

        metadata: dict[str, Any],

        comments: list[str],

    ) -> dict[str, Any] | None:

        gateway = get_llm_gateway()

        comment_block = "\n".join(f"- {c}" for c in comments[:15]) if comments else "none"

        prompt = (

            "Extract structured work context from this ticket. Return ONLY valid JSON with keys: "

            "requirements (string[]), decisions (string[]), constraints (string[]), "

            "open_questions (string[]), intent_type (feature|bug|refactor|spike).\n"

            f"Title: {title}\n"

            f"Description: {body or 'none'}\n"

            f"Comments:\n{comment_block}\n"

            f"Metadata: {json.dumps(metadata)}\n"

        )

        try:
            with usage_scope(operation=OP_WORK_ENRICH):
                content = await gateway.complete(prompt) or ""

            start = content.find("{")

            end = content.rfind("}")

            if start < 0 or end <= start:

                return None

            return json.loads(content[start : end + 1])

        except Exception as exc:

            logger.warning("work.enricher.llm_failed", error=str(exc))

            return None


