# Architecture decision record — V0.1

| ID | Decision | Rationale |
|---|---|---|
| ADR-01 | Modular monolith | Small single-user prototype |
| ADR-02 | Canonical JSON, derived DXF/SVG/PDF | Stable revision semantics and provider independence |
| ADR-03 | One bounded agent + deterministic tools | Reduce drafting back-and-forth; control failure modes |
| ADR-04 | LLMProvider protocol, Anthropic + Ollama | Compare cloud and local without changing domain |
| ADR-05 | Local-only default, explicit cloud policy, no fallback | Protect confidential drawings |
| ADR-06 | ezdxf and Shapely | Editable CAD output without AutoCAD plugin |
| ADR-07 | SQLite + filesystem | Simple local persistence |
| ADR-08 | Rectangular, axis-aligned preliminary drafting only | Avoid autonomous architecture and scope creep |
| ADR-09 | Offline deterministic pipeline first | Isolate CAD correctness before AI integration |
| ADR-10 | Local vLLM adapter (OpenAI-compatible chat API, loopback only) | User-approved; reuse an existing local GPU-served Qwen model under LOCAL_ONLY |

## Open questions (do not invent answers)
- Actual restaurant drawing types and target AutoCAD version; sample files not yet supplied.
- Required drawing standards, units, layers, symbols, title blocks and equipment details.
- Whether owner specifies exact layout or expects independent space design.
- Confidentiality agreements, data residency/retention, cloud authorization; local GPU/CPU/RAM.
- Which installed local model passes tool-use and drawing quality tests; exact Claude model ID to verify at implementation.
- Commercial naming/trademark/domain not checked.

Prototype constraints and internal schema are engineering proposals made from the conversation, not confirmed requirements from the client. Record new decisions explicitly rather than silently expanding scope.
