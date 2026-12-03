# 01 — Product and scope

## Primary user and value
A single company owner requests drawings and changes without operating CAD. Reduce routine drafting coordination; optimize for correct deliverables and few clarification turns, not model token cost. The prototype is not an autonomous architect and does not replace legally required professional review.

## V0.1 user journey
1. Describe a building floor plan in natural language and select an authorized inference mode, or import an existing canonical JSON drawing.
2. Ask focused clarification questions for essential missing information; make noncritical defaults explicit.
3. Review a validated candidate and its dimensions, assumptions and checks before accepting it as revision 01.
4. Request a targeted change (e.g. move an entrance 1 m left along the same wall) or make supported property edits in the inspector.
5. View immutable revisions and export DXF/PDF. Previous accepted revisions remain available.

## Included
- Single-user local web workspace; chat, project selection, drawing preview, revision history, export.
- General 2D building floor plans (homes, offices, shops and restaurants): fixed rectangular building footprint; axis-aligned walls and simple orthogonal room outlines; wall-hosted doors/windows; labels/dimensions; a small vetted library of fixed-size furniture and common fixtures.
- Focused drafting tools: copy, mirror and linear array for catalog/custom fixtures; continuous/dashed wall and room outlines; solid/diagonal room fills; deterministic checks for near-miss partition junctions.
- Conversational first-plan creation, explicit dimensions when known, simple template-driven layouts, targeted agent revisions and validated property-level manual edits.
- One bounded tool-calling agent; Anthropic and Ollama adapters; one provider fixed per run.
- Deterministic geometry and requirement checks; up to three correction rounds; immutable valid revisions.
- Actual editable DXF, matching SVG and PDF, marked PRELIMINARY — NOT FOR CONSTRUCTION in preview and drawing sheet.

## Excluded
Imported DWG/DXF edits, non-floor-plan or unbounded image/document conversion, curved or non-orthogonal footprints, arbitrary 2D CAD, 3D/BIM/Revit, native DWG export, AutoCAD plugin, advanced layout optimization, fire/egress/accessibility/structural/MEP certification, arbitrary equipment design, takeoffs, estimates, scheduling, RAG, custom training, multi-agent systems, multi-user roles, SaaS, cloud deployment, distributed queues, and automatic cloud fallback.

## Product guardrails
Do not promise permit-ready drawings. Show assumptions, unverified requirements and warnings separately from geometry errors. Do not label a plan compliant just because geometry checks passed. Room outlines must be simple orthogonal polygons within their rectangular bounds; the automatic room-splitting planner supports rectangular host rooms only. Drafting tools and rule changes must use the same validated operations for user and AI. Ask for missing essential constraints, or report unsupported requests without silently approximating them. If impossible, preserve the previous drawing and explain the conflict.

## Discovery gate (parallel, not a blocker to offline fixtures)
Request authorized/sanitized building floor plans, original instructions, common revisions, target software/version, units, block/layer conventions and the user's definition of acceptable output. Confirm target building types and whether the fixed-size fixture catalog is sufficient. Do not treat these examples as evidence of code compliance.
