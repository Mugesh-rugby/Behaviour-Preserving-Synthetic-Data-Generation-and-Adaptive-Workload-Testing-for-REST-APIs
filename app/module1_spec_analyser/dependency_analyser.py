"""Evidence-based identification of producer -> consumer dependencies.

Algorithm (see docs/module1_documentation.md for the full description)
----------------------------------------------------------------------
1. **Documented links.** OpenAPI ``links`` in responses are explicit statements
   by the API author. They create edges with confidence 1.0 and
   ``evidence_kind = "documented"``.

2. **Consumed identifiers** of every operation:
   path parameters (``{order_id}``), identifier-like query parameters and
   identifier-like request-body fields (``user_id``, ``items[].product_id``).
   Field names are converted to *entities* (``user_id`` -> ``user``). A plain
   ``id`` carries no entity and is never matched by name: a path parameter
   ``{id}`` takes its entity from the preceding path segment, and a generic
   ``id`` in a request body is reported as unresolved.

3. **Produced identifiers.** Only creating operations (``POST``) and
   collection listings (``GET /things``) can produce identifiers. Evidence is
   graded:

   =====================================================  =====
   response documents ``<entity>_id`` for the created      0.90
   resource
   response documents generic ``id`` and the path names    0.85
   the resource (``POST /users`` -> ``user``)
   response schema is the component named like the         0.60
   resource but exposes no identifier
   no response schema documented - REST naming only        0.45
   response schema documented but exposes no identifier    0.35
   response contains a *foreign* ``<other>_id``            0.40
   collection listing (fallback only, factor)              x0.70
   =====================================================  =====

   Foreign identifiers that the operation also *receives* in its request are
   echoes, not products, and are ignored.

4. **Matching.** A consumer identifier of entity *E* is linked to the best
   producer(s) of *E*. Producers scoring below half of the best candidate are
   discarded. Several remaining candidates make the relationship *ambiguous*
   (score x0.8, reported in ``ambiguous``). Creating operations take precedence
   over listings; listings are only a fallback.

5. **Scoring.** ``producer x consumer x type_compatibility x ambiguity``.
   Consumer factors: entity-named path parameter 1.0, generic path parameter
   with path context 0.9, entity-named body field 0.9, query parameter 0.8,
   nested generic ``parent.id`` 0.6. Bindings are merged into **one edge per
   operation pair**, so no duplicate graph edges exist.

Identifiers that cannot be linked are returned in ``unresolved`` with a reason.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.models.api_models import (
    AmbiguousRelation,
    DependencyEdge,
    DependencyReport,
    EndpointInfo,
    EvidenceItem,
    IdentifierBinding,
    LinkInfo,
    UnresolvedRelation,
)

from .naming import PathInfo, analyse_path, entity_for_path_param, entity_from_name, parse_identifier_name
from .schema_analyser import flatten_fields

logger = logging.getLogger(__name__)

WRAPPER_TOKENS = {
    "data", "result", "results", "item", "items", "payload", "response", "body",
    "content", "records", "record", "list", "values", "value",
}
SCALAR_TYPES = {None, "integer", "string", "number"}
AMBIGUITY_FACTOR = 0.8
TYPE_MISMATCH_FACTOR = 0.7
LISTING_FACTOR = 0.7
DISCARD_RATIO = 0.5

_BASIS_TEXT = {
    "documented_link": "an OpenAPI link declared in the response",
    "response_schema_field": "an identifier field documented in the response schema",
    "response_schema_ref": "the response schema reusing the resource's component schema (no identifier field found)",
    "collection_listing": "a collection listing that returns existing resources",
    "resource_naming": "REST resource naming only (no identifier documented in the response)",
}


def confidence_level(score: float) -> str:
    if score >= 0.75:
        return "high"
    if score >= 0.5:
        return "medium"
    return "low"


# ---------------------------------------------------------------------------
# Internal fact records
# ---------------------------------------------------------------------------
@dataclass
class _Consumed:
    entity: str
    name: str
    path: str
    location: str  # path_parameter | query_parameter | request_body
    required: bool
    score: float
    type: str | None
    note: str


@dataclass
class _Produced:
    entity: str
    score: float
    basis: str
    field_path: str | None
    field_type: str | None
    description: str
    foreign: bool = False


@dataclass
class _Facts:
    ep: EndpointInfo
    info: PathInfo
    consumed: list[_Consumed] = field(default_factory=list)
    produces: dict[str, _Produced] = field(default_factory=dict)


class DependencyAnalyser:
    """Infer producer -> consumer relationships between operations."""

    def __init__(self, endpoints: list[EndpointInfo], min_confidence: float = 0.3) -> None:
        self.endpoints = endpoints
        self.min_confidence = min_confidence
        self.order = {ep.operation_key: i for i, ep in enumerate(endpoints)}
        self.by_key = {ep.operation_key: ep for ep in endpoints}
        self.by_operation_id: dict[str, EndpointInfo] = {}
        for ep in endpoints:
            self.by_operation_id.setdefault(ep.operation_id, ep)
        self.report = DependencyReport()
        self._unresolved_seen: set[tuple] = set()
        self._bindings: dict[tuple[str, str], list[IdentifierBinding]] = {}
        self._facts: dict[str, _Facts] = {}

    # ------------------------------------------------------------------
    # public
    # ------------------------------------------------------------------
    def analyse(self) -> DependencyReport:
        for ep in self.endpoints:
            facts = _Facts(ep=ep, info=analyse_path(ep.path))
            facts.consumed = self._consumed(facts)
            facts.produces = self._produces(facts)
            self._facts[ep.operation_key] = facts

        self._documented_links()
        self._infer()
        self.report.edges = self._build_edges()
        return self.report

    # ------------------------------------------------------------------
    # consumed identifiers
    # ------------------------------------------------------------------
    def _unresolved(self, ep: EndpointInfo, field_name: str, location: str, entity: str | None, reason: str) -> None:
        key = (ep.operation_key, field_name, location, entity, reason)
        if key in self._unresolved_seen:
            return
        self._unresolved_seen.add(key)
        self.report.unresolved.append(
            UnresolvedRelation(operation_key=ep.operation_key, field=field_name, location=location, entity=entity, reason=reason)
        )

    def _consumed(self, facts: _Facts) -> list[_Consumed]:
        ep = facts.ep
        out: list[_Consumed] = []
        seen: set[tuple[str, str, str]] = set()

        def add(item: _Consumed) -> None:
            key = (item.entity, item.location, item.path)
            if key not in seen:
                seen.add(key)
                out.append(item)

        for param in ep.parameters:
            ident = parse_identifier_name(param.name)
            if ident is None or param.location not in {"path", "query"}:
                continue
            ptype = param.schema_node.type if param.schema_node else None
            if param.location == "path":
                if ident.is_generic:
                    entity = entity_for_path_param(ep.path, param.name)
                    if entity is None:
                        self._unresolved(ep, param.name, "path_parameter", None,
                                         "Generic path parameter without a preceding resource segment; entity unknown.")
                        continue
                    add(_Consumed(entity, param.name, param.name, "path_parameter", True, 0.9, ptype,
                                  f"generic path parameter '{{{param.name}}}' interpreted from the path context ('{entity}')"))
                else:
                    assert ident.entity is not None
                    add(_Consumed(ident.entity, param.name, param.name, "path_parameter", True, 1.0, ptype,
                                  f"path parameter '{{{param.name}}}' names entity '{ident.entity}'"))
            elif not ident.is_generic:
                assert ident.entity is not None
                add(_Consumed(ident.entity, param.name, param.name, "query_parameter", param.required, 0.8, ptype,
                              f"query parameter '{param.name}' names entity '{ident.entity}' (often a filter, not a hard requirement)"))

        if ep.request_body:
            for node in ep.request_body.content.values():
                for f in flatten_fields(node):
                    if f.read_only or f.type == "object":
                        continue
                    ident = parse_identifier_name(f.name)
                    if ident is None:
                        continue
                    tokens = [t.replace("[]", "") for t in f.path.split(".")]
                    tokens = [t for t in tokens if t]
                    if ident.is_generic:
                        if len(tokens) >= 2:
                            entity = entity_from_name(tokens[-2])
                            if entity:
                                add(_Consumed(entity, f.name, f.path, "request_body", ep.request_body.required and f.required,
                                              0.6, f.item_type if f.type == "array" else f.type,
                                              f"nested generic identifier '{f.path}' under '{tokens[-2]}'"))
                                continue
                        self._unresolved(ep, f.path, "request_body", None,
                                         f"Generic identifier '{f.name}' ignored: it carries no entity information.")
                        continue
                    assert ident.entity is not None
                    ftype = f.item_type if f.type == "array" else f.type
                    add(_Consumed(ident.entity, f.name, f.path, "request_body", ep.request_body.required and f.required,
                                  0.9, ftype, f"request field '{f.path}' names entity '{ident.entity}'"))
        return out

    # ------------------------------------------------------------------
    # produced identifiers
    # ------------------------------------------------------------------
    def _produces(self, facts: _Facts) -> dict[str, _Produced]:
        ep, info = facts.ep, facts.info
        is_listing = ep.method == "GET" and not info.is_item and info.action is None and info.resource_entity is not None
        if ep.method != "POST" and not is_listing:
            return {}

        primary = {e for e in (info.resource_entity, info.qualified_entity) if e}
        found: dict[str, _Produced] = {}

        def offer(entity: str, produced: _Produced) -> None:
            current = found.get(entity)
            if current is None or produced.score > current.score:
                found[entity] = produced

        success = [r for r in ep.responses if r.status_code.startswith("2")]
        documented = [(r, media, node) for r in success for media, node in r.content.items() if node is not None]

        for response, media, node in documented:
            for f in flatten_fields(node):
                if f.write_only or f.type == "object":
                    continue
                ident = parse_identifier_name(f.name)
                if ident is None:
                    continue
                tokens = [t.replace("[]", "") for t in f.path.split(".")]
                tokens = [t for t in tokens if t]
                if is_listing and not f.in_array:
                    continue

                if ident.is_generic:
                    stripped = tokens
                    while len(stripped) > 1 and stripped[0].lower() in WRAPPER_TOKENS:
                        stripped = stripped[1:]
                    if len(stripped) == 1 and info.resource_entity:
                        entity, base, foreign = info.resource_entity, 0.85, False
                    elif len(stripped) == 2:
                        entity = entity_from_name(stripped[0]) or ""
                        if not entity:
                            continue
                        foreign = entity not in primary
                        base = 0.4 if foreign else 0.85
                    else:
                        continue
                else:
                    assert ident.entity is not None
                    entity = ident.entity
                    foreign = entity not in primary
                    base = 0.4 if foreign else 0.9

                if is_listing:
                    if foreign:
                        continue
                    basis, score = "collection_listing", round(base * LISTING_FACTOR, 4)
                    text = (f"{ep.operation_key} lists existing '{entity}' resources and exposes "
                            f"'{f.path}' ({f.type or 'untyped'}) in its {response.status_code} response.")
                else:
                    basis, score = "response_schema_field", base
                    qualifier = " (foreign identifier: the response contains another resource's id)" if foreign else ""
                    text = (f"{ep.operation_key} {response.status_code} response documents '{f.path}' "
                            f"({f.type or 'untyped'}) identifying '{entity}'{qualifier}.")
                produced = _Produced(entity, score, basis, f.path, f.item_type if f.type == "array" else f.type, text, foreign)
                offer(entity, produced)
                if entity in primary:
                    for alias in primary:
                        offer(alias, produced)

        if not is_listing and primary and not any(e in found for e in primary):
            entity = info.resource_entity or next(iter(primary))
            ref_names = {entity_from_name(n.ref_name) for _, _, n in documented if n.ref_name}
            if documented and ref_names & primary:
                produced = _Produced(
                    entity, 0.6, "response_schema_ref", None, None,
                    f"{ep.operation_key} returns the '{entity}' component schema but no identifier property was found in it.",
                )
            elif documented:
                produced = _Produced(
                    entity, 0.35, "resource_naming", None, None,
                    f"{ep.operation_key} documents a response schema without an identifier; it is assumed to create "
                    f"resource '{entity}' only because of the URL naming.",
                )
            else:
                produced = _Produced(
                    entity, 0.45, "resource_naming", None, None,
                    f"{ep.operation_key} documents no response schema; it is assumed to create resource "
                    f"'{entity}' only because of the URL naming (REST convention).",
                )
            for alias in primary:
                offer(alias, produced)
        return found

    # ------------------------------------------------------------------
    # documented links
    # ------------------------------------------------------------------
    def _documented_links(self) -> None:
        for ep in self.endpoints:
            for response in ep.responses:
                for link in response.links:
                    target = self._link_target(link)
                    if target is None:
                        self._unresolved(ep, link.name, "link", None,
                                         "Link target could not be resolved (unknown operationId/operationRef).")
                        continue
                    if target.operation_key == ep.operation_key:
                        continue
                    bindings = self._link_bindings(ep, target, link, response.status_code)
                    self._bindings.setdefault((ep.operation_key, target.operation_key), []).extend(bindings)

    def _link_target(self, link: LinkInfo) -> EndpointInfo | None:
        if link.operation_id:
            return self.by_operation_id.get(link.operation_id)
        ref = link.operation_ref or ""
        if ref.startswith("#/paths/"):
            tokens = ref[len("#/paths/"):].split("/")
            if len(tokens) == 2:
                path = tokens[0].replace("~1", "/").replace("~0", "~")
                return self.by_key.get(f"{tokens[1].upper()} {path}")
        return None

    def _link_bindings(self, source: EndpointInfo, target: EndpointInfo, link: LinkInfo, status: str) -> list[IdentifierBinding]:
        evidence = [EvidenceItem(kind="documented_link",
                                 description=f"{source.operation_key} response {status} declares link '{link.name}' to {target.operation_key}.")]
        bindings: list[IdentifierBinding] = []
        for raw_name, expression in link.parameters.items():
            name = raw_name.split(".")[-1]
            location = "request_body"
            for param in target.parameters:
                if param.name == name:
                    location = "path_parameter" if param.location == "path" else "query_parameter"
                    break
            ident = parse_identifier_name(name)
            entity = (ident.entity if ident and ident.entity else None) or entity_for_path_param(target.path, name) \
                or analyse_path(target.path).resource_entity or name
            produced_field = None
            if expression.startswith("$response.body#/"):
                produced_field = expression.split("#/", 1)[1].replace("/", ".")
            bindings.append(IdentifierBinding(
                entity=entity, produced_field=produced_field, consumed_field=name, consumed_location=location,  # type: ignore[arg-type]
                consumer_required=location == "path_parameter", producer_basis="documented_link", confidence_score=1.0,
                evidence=evidence + [EvidenceItem(kind="documented_link", description=f"Link parameter '{raw_name}' = '{expression}'.")],
            ))
        if not bindings:
            entity = analyse_path(target.path).resource_entity or "unknown"
            bindings.append(IdentifierBinding(
                entity=entity, consumed_field="(unspecified)", consumed_location="request_body", consumer_required=False,
                producer_basis="documented_link", confidence_score=1.0, evidence=evidence,
            ))
        return bindings

    # ------------------------------------------------------------------
    # heuristic matching
    # ------------------------------------------------------------------
    def _select_producers(self, consumer: _Facts, item: _Consumed) -> list[tuple[_Facts, _Produced]]:
        def candidates(listing: bool) -> list[tuple[_Facts, _Produced]]:
            found: list[tuple[_Facts, _Produced]] = []
            for facts in self._facts.values():
                if facts.ep.operation_key == consumer.ep.operation_key:
                    continue
                produced = facts.produces.get(item.entity)
                if produced is None or (produced.basis == "collection_listing") != listing:
                    continue
                if produced.foreign and item.entity in {c.entity for c in facts.consumed}:
                    continue  # echo of an input, not a product
                found.append((facts, produced))
            return found

        chosen = candidates(False) or candidates(True)
        if not chosen:
            return []
        best = max(p.score for _, p in chosen)
        kept = [(f, p) for f, p in chosen if p.score >= DISCARD_RATIO * best]
        kept.sort(key=lambda fp: (-fp[1].score, self.order[fp[0].ep.operation_key]))
        return kept

    def _infer(self) -> None:
        for consumer in self._facts.values():
            for item in consumer.consumed:
                producers = self._select_producers(consumer, item)
                if not producers:
                    self._unresolved(
                        consumer.ep, item.path, item.location, item.entity,
                        f"No operation was found that produces an identifier for entity '{item.entity}'.",
                    )
                    continue
                ambiguous = len(producers) > 1
                if ambiguous:
                    self.report.ambiguous.append(AmbiguousRelation(
                        consumer=consumer.ep.operation_key, entity=item.entity, consumed_field=item.path,
                        candidate_producers=[f.ep.operation_key for f, _ in producers],
                        note=(f"{len(producers)} operations could have produced '{item.entity}'; "
                              "the specification does not say which one is used."),
                    ))
                for producer, produced in producers:
                    self._add_binding(consumer, item, producer, produced, ambiguous, len(producers))

    def _add_binding(self, consumer: _Facts, item: _Consumed, producer: _Facts, produced: _Produced,
                     ambiguous: bool, candidate_count: int) -> None:
        score = produced.score * item.score
        evidence = [
            EvidenceItem(kind="producer", description=produced.description),
            EvidenceItem(kind="consumer", description=f"{consumer.ep.operation_key}: {item.note}."),
        ]
        if produced.basis == "collection_listing":
            evidence.append(EvidenceItem(
                kind="note", description=f"No creating operation documents '{item.entity}' identifiers, "
                                         "so an existing-resource listing is used as the source (lower weight)."))
        if produced.field_type and item.type and produced.field_type != item.type \
                and {produced.field_type, item.type} != {"integer", "number"} \
                and produced.field_type in SCALAR_TYPES and item.type in SCALAR_TYPES:
            score *= TYPE_MISMATCH_FACTOR
            evidence.append(EvidenceItem(
                kind="type_check",
                description=f"Type mismatch: produced as '{produced.field_type}' but consumed as '{item.type}'."))
        if ambiguous:
            score *= AMBIGUITY_FACTOR
            evidence.append(EvidenceItem(
                kind="ambiguity", description=f"{candidate_count} candidate producers for '{item.entity}'."))
        score = round(score, 3)

        if score < self.min_confidence:
            self._unresolved(
                consumer.ep, item.path, item.location, item.entity,
                f"Candidate producer {producer.ep.operation_key} scored {score}, below the "
                f"threshold {self.min_confidence}.",
            )
            return

        key = (producer.ep.operation_key, consumer.ep.operation_key)
        existing = self._bindings.setdefault(key, [])
        if any(b.consumed_field == item.name and b.consumed_location == item.location and b.entity == item.entity
               and b.producer_basis == "documented_link" for b in existing):
            return  # already covered by an explicit link
        existing.append(IdentifierBinding(
            entity=item.entity, produced_field=produced.field_path, consumed_field=item.path,
            consumed_location=item.location,  # type: ignore[arg-type]
            consumer_required=item.required, producer_basis=produced.basis,  # type: ignore[arg-type]
            confidence_score=score, evidence=evidence,
        ))

    # ------------------------------------------------------------------
    # edges
    # ------------------------------------------------------------------
    def _build_edges(self) -> list[DependencyEdge]:
        edges: list[DependencyEdge] = []
        ambiguous_pairs = {(c, e) for a in self.report.ambiguous for c in [a.consumer] for e in [a.entity]}
        for (source_key, target_key), bindings in self._bindings.items():
            if not bindings:
                continue
            source, target = self.by_key[source_key], self.by_key[target_key]
            bindings = sorted(bindings, key=lambda b: (-b.confidence_score, b.consumed_field))
            best = bindings[0]
            documented = any(b.producer_basis == "documented_link" for b in bindings)
            score = round(max(b.confidence_score for b in bindings), 3)
            locations = {b.consumed_location for b in bindings}
            if documented:
                relationship = "documented_link"
            elif len(locations) > 1:
                relationship = "multiple_identifier_dependency"
            else:
                relationship = f"{best.consumed_location}_dependency"
            ambiguous = any((target_key, b.entity) in ambiguous_pairs and b.producer_basis != "documented_link" for b in bindings) \
                and not documented
            entities = sorted({b.entity for b in bindings})
            edges.append(DependencyEdge(
                source=source_key, target=target_key,
                source_operation_id=source.operation_id, target_operation_id=target.operation_id,
                relationship_type=relationship,
                evidence_kind="documented" if documented else "inferred",
                identifiers=entities, bindings=bindings,
                confidence_score=score, confidence_level=confidence_level(score),  # type: ignore[arg-type]
                ambiguous=ambiguous, explanation=self._explain(source_key, target_key, best, entities, documented, ambiguous),
            ))
        edges.sort(key=lambda e: (self.order[e.source], self.order[e.target]))
        return edges

    @staticmethod
    def _explain(source: str, target: str, best: IdentifierBinding, entities: list[str], documented: bool, ambiguous: bool) -> str:
        if documented:
            return f"{source} declares an OpenAPI link to {target}; this relationship is explicitly documented."
        text = (
            f"{target} consumes {', '.join(repr(e) for e in entities)} identifier(s) via {best.consumed_location.replace('_', ' ')} "
            f"'{best.consumed_field}'; {source} is inferred to supply it based on {_BASIS_TEXT[best.producer_basis]}. "
            "This is an inference from the specification, not a documented fact."
        )
        if ambiguous:
            text += " Ambiguous: other operations are equally plausible producers."
        return text
