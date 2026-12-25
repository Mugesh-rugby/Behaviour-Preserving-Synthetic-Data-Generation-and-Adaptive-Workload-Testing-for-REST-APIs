"""Build one concrete HTTP request for a workflow step (Feature 3, Feature 7 - but
kept separate from actually sending it; see ``api_client.py``).

Request body field *values* are generated with Module 2's own
``ValueGenerator`` (reused, not reimplemented) from the endpoint's real
request-body schema, which Module 1 already fully resolved (``$ref``\\ s
expanded, constraints intact). Any field that a real dependency edge or a
same-workflow credential-reuse rule says must carry a specific value is then
overridden with that value - generated realism first, state-driven
correctness second.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.models.api_models import AnalysisResult, EndpointInfo, SchemaNode, SecuritySchemeInfo
from app.module2_synthetic_data.schema_analyser import schema_node_to_field_spec
from app.module2_synthetic_data.value_generators import ValueGenerator
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowStep
from app.module3_behaviour_engine.state_manager import StateManager

REQUEST_BODY_STATE_PREFIX = "__request_body::"


@dataclass
class PreparedRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, Any] = field(default_factory=dict)
    json_body: dict[str, Any] | None = None
    data_selections: dict[str, Any] = field(default_factory=dict)
    error_type: str | None = None  # "missing_credential" | "missing_path_param" | None
    error_detail: str | None = None


def _generate_object(node: SchemaNode, value_generator: ValueGenerator, path_prefix: str, unique_scope: str) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for name, prop in node.properties.items():
        path = f"{path_prefix}.{name}" if path_prefix else name
        if prop.type == "array" and prop.items is not None and prop.items.type == "object":
            count = max(prop.min_items or 1, 1)
            body[name] = [
                _generate_object(prop.items, value_generator, f"{path}[]", unique_scope)
                for _ in range(min(count, 3))
            ]
        elif prop.type == "object" and prop.properties:
            body[name] = _generate_object(prop, value_generator, path, unique_scope)
        else:
            spec = schema_node_to_field_spec(name, prop, name in node.required_fields, path)
            unique_key = f"{unique_scope}.{path}" if spec.format == "email" else None
            body[name] = value_generator.generate(spec, unique_key=unique_key)
    return body


_SET_TOKEN_RE = re.compile(r"([^.\[\]]+)(\[\d+\]|\[\])?")


def _set_in_body(body: dict[str, Any], dotted_path: str, value: Any) -> bool:
    """Set ``value`` at ``dotted_path`` (``"user_id"``, ``"items[].product_id"``) inside
    an already-generated body. ``[]`` targets the first element; ``[n]`` targets a
    specific array element. This mirrors ``state_manager.extract_path`` so
    the two halves of the state-flow mechanism stay symmetric. Returns whether the
    path actually existed (an override that can't be placed is reported, not silently dropped).
    """
    tokens = list(_SET_TOKEN_RE.finditer(dotted_path))
    current: Any = body
    for i, match in enumerate(tokens):
        key, array_token = match.group(1), match.group(2)
        is_last = i == len(tokens) - 1
        if not isinstance(current, dict) or key not in current:
            return False
        if is_last and array_token is None:
            current[key] = value
            return True
        current = current[key]
        if array_token is not None:
            if not isinstance(current, list):
                return False
            index_match = re.fullmatch(r"\[(\d+)\]", array_token)
            index = int(index_match.group(1)) if index_match else 0
            if not 0 <= index < len(current):
                return False
            current = current[index]
    return False


class RequestBuilder:
    def __init__(
        self,
        result: AnalysisResult,
        value_generator: ValueGenerator,
        config: SimulationConfig,
        dataset: DatasetSource | None = None,
        record_selector: DatasetRecordSelector | None = None,
    ) -> None:
        self.security_schemes: dict[str, SecuritySchemeInfo] = {s.name: s for s in result.security_schemes}
        self.value_generator = value_generator
        self.config = config
        self.dataset = dataset
        self.record_selector = record_selector or DatasetRecordSelector(
            dataset, config.seed, config.product_selection_mode
        )

    @staticmethod
    def _normalise_dataset_value(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        candidate = value
        for _ in range(2):
            try:
                decoded = json.loads(candidate)
            except (TypeError, ValueError):
                break
            if not isinstance(decoded, str):
                return decoded
            candidate = decoded
        return value

    def _build_body(
        self,
        endpoint: EndpointInfo,
        step: WorkflowStep,
        state: StateManager,
        workflow: WorkflowDefinition,
    ) -> tuple[dict[str, Any] | None, dict[str, Any], str | None, str | None]:
        if endpoint.request_body is None:
            return None, {}, None, None
        schema = endpoint.request_body.content.get("application/json")
        if schema is None:
            return None, {}, None, None
        body = _generate_object(schema, self.value_generator, "", endpoint.operation_key)
        selections: dict[str, Any] = {}

        selection = None
        fk_match: bool | None = None
        fk_details: dict[str, Any] = {}
        if endpoint.operation_kind in {"create", "update"}:
            if endpoint.resource_entity in {"cart_item", "item"} and self.dataset is not None:
                selected_product = state.get("__dataset_record::product")
                product_pk = self.dataset.primary_keys.get("product", ["id"])
                selected_product_id = (
                    selected_product.get(product_pk[0]) if isinstance(selected_product, dict) and product_pk else None
                )
                if selected_product_id is not None and "cart_item" in self.dataset.entity_names:
                    selection = self.record_selector.select_related_record(
                        "cart_item", "product_id", selected_product_id
                    )
                    fk_match = selection is not None
                    if selection is not None:
                        fk_details["synthetic_product_id"] = selection.record.get("product_id")
                    else:
                        fk_details["expected_synthetic_product_id"] = selected_product_id
                        selection = self.record_selector.select_record_for_fields("cart_item", set(body))
                        if selection is not None:
                            fk_details["synthetic_product_id"] = selection.record.get("product_id")
                else:
                    selection = self.record_selector.select_record_for_fields(endpoint.resource_entity, set(body))
            elif endpoint.resource_entity == "order" and self.dataset is not None:
                selected_user = state.get("__dataset_record::user")
                user_pk = self.dataset.primary_keys.get("user", ["id"])
                selected_user_id = (
                    selected_user.get(user_pk[0]) if isinstance(selected_user, dict) and user_pk else None
                )
                if selected_user_id is not None and "order" in self.dataset.entity_names:
                    selection = self.record_selector.select_related_record("order", "user_id", selected_user_id)
                    fk_match = selection is not None
                    if selection is not None:
                        fk_details["synthetic_user_id"] = selection.record.get("user_id")
                    else:
                        fk_details["expected_synthetic_user_id"] = selected_user_id
                        selection = self.record_selector.select_record_for_fields("order", set(body))
                        if selection is not None:
                            fk_details["synthetic_user_id"] = selection.record.get("user_id")
                else:
                    selection = self.record_selector.select_record_for_fields(endpoint.resource_entity, set(body))
            else:
                selection = self.record_selector.select_record_for_fields(endpoint.resource_entity, set(body))
        if selection is not None:
            primary_key = self.dataset.primary_keys.get(selection.entity, []) if self.dataset else []
            record_id = selection.record.get(primary_key[0]) if primary_key else None
            entry: dict[str, Any] = {"synthetic_record_id": record_id, **fk_details}
            if fk_match is not None:
                entry["fk_match"] = fk_match
            selections[selection.entity] = entry
            state.set(f"__dataset_record::{selection.entity}", selection.record)
            for name, value in selection.record.items():
                if name in body and not name.endswith("_id") and name not in primary_key and value is not None:
                    body[name] = self._normalise_dataset_value(value)

            if endpoint.resource_entity == "order" and self.dataset is not None and record_id is not None:
                order_items = self.dataset.records_for_foreign_key("order_item", "order_id", record_id)
                if order_items and isinstance(body.get("items"), list):
                    item_schema = schema.properties.get("items")
                    item_node = item_schema.items if item_schema is not None else None
                    generated_items: list[dict[str, Any]] = []
                    for record in order_items:
                        if item_node is None:
                            continue
                        item = _generate_object(
                            item_node, self.value_generator, "items[]", endpoint.operation_key
                        )
                        for name, value in record.items():
                            if name in item and not name.endswith("_id") and value is not None:
                                item[name] = self._normalise_dataset_value(value)
                        generated_items.append(item)
                    if generated_items:
                        body["items"] = generated_items
                        order_item_pk = self.dataset.primary_keys.get("order_item", [""])[0]
                        selections["order_item"] = {
                            "synthetic_record_ids": [record.get(order_item_pk) for record in order_items],
                            "synthetic_order_id": record_id,
                            "synthetic_product_ids": [record.get("product_id") for record in order_items],
                            "fk_match": all(record.get("order_id") == record_id for record in order_items),
                        }

        for consumption in step.consumes:
            if consumption.location != "request_body":
                continue
            if not state.has(consumption.state_key):
                if consumption.required:
                    return body, selections, "missing_state_value", (
                        f"Required value '{consumption.state_key}' is unavailable for "
                        f"request field '{consumption.param_name}'."
                    )
                continue
            if consumption.state_key.endswith("_id") and state.provenance(consumption.state_key) != "target_api":
                return body, selections, "invalid_reference", (
                    f"'{consumption.state_key}' did not originate from a target API response."
                )

            if consumption.param_name.endswith("product_id") and state.has("cart_product_ids"):
                product_ids = state.get("cart_product_ids")
                items = body.get("items")
                if consumption.param_name.startswith("items[].") and isinstance(items, list):
                    if not product_ids:
                        return body, selections, "invalid_reference", "No target API product IDs are available for order items."
                    if len(items) < len(product_ids):
                        template = dict(items[-1]) if items else {}
                        items.extend(dict(template) for _ in range(len(product_ids) - len(items)))
                    del items[len(product_ids):]
                    for index, product_id in enumerate(product_ids):
                        if not _set_in_body(body, f"items[{index}].product_id", product_id):
                            return body, selections, "invalid_payload_path", (
                                f"Could not place target API product ID in order item {index}."
                            )
                    continue

            if not _set_in_body(body, consumption.param_name, state.get(consumption.state_key)):
                if consumption.required:
                    return body, selections, "invalid_payload_path", (
                        f"Required request field '{consumption.param_name}' does not exist in the generated payload."
                    )
            if consumption.state_key == "product_id":
                selected_product = state.get("__dataset_record::product")
                product_key = self.dataset.primary_keys.get("product", []) if self.dataset else []
                selections["product"] = {
                    "source": "module2" if selected_product is not None else "target_api",
                    "synthetic_record_id": (
                        selected_product.get(product_key[0]) if selected_product is not None and product_key else None
                    ),
                    "target_api_id": state.get("product_id"),
                }

        source_op_key = workflow.credential_sources.get(step.operation_key)
        if source_op_key is not None:
            source_body = state.get(f"{REQUEST_BODY_STATE_PREFIX}{source_op_key}")
            if isinstance(source_body, dict):
                for field_name, value in source_body.items():
                    if field_name in body:
                        body[field_name] = value
        product_ids = state.get("api_product_ids", [])
        for consumption in step.consumes:
            if consumption.location == "request_body" and consumption.state_key == "product_id":
                if state.get("product_id") not in product_ids:
                    return body, selections, "invalid_reference", (
                        "Selected product ID is not present in the target API catalogue response."
                    )
        return body, selections, None, None

    def _build_auth(self, endpoint: EndpointInfo, state: StateManager) -> tuple[dict[str, str], dict[str, Any], str | None, str | None]:
        headers: dict[str, str] = {}
        query: dict[str, Any] = {}
        if not endpoint.security.auth_required or not endpoint.security.requirements:
            return headers, query, None, None
        # An OpenAPI security requirement is an OR of alternatives; the first
        # alternative this spec declares is used (good enough for a simulator -
        # real clients pick one scheme too, they don't satisfy every alternative).
        alternative = endpoint.security.requirements[0]
        for scheme_name in alternative:
            scheme = self.security_schemes.get(scheme_name)
            if scheme is None:
                continue
            if scheme.category == "http_bearer":
                token = state.get("auth_token")
                if not token:
                    return headers, query, "missing_credential", f"No 'auth_token' in session state for bearer scheme '{scheme_name}'."
                headers["Authorization"] = f"Bearer {token}"
            elif scheme.category == "api_key":
                if not self.config.api_key:
                    return headers, query, "missing_credential", f"No static API key configured for scheme '{scheme_name}'."
                target = headers if scheme.api_key_in == "header" else query
                target[scheme.api_key_name or scheme_name] = self.config.api_key
            else:
                return headers, query, "missing_credential", f"Unsupported security scheme category '{scheme.category}' for '{scheme_name}'."
        return headers, query, None, None

    def build(self, step: WorkflowStep, endpoint: EndpointInfo, state: StateManager, workflow: WorkflowDefinition) -> PreparedRequest:
        path = endpoint.path
        for param in endpoint.parameters:
            if param.location != "path":
                continue
            consumption = next((c for c in step.consumes if c.location == "path_parameter" and c.param_name == param.name), None)
            value = state.get(consumption.state_key) if consumption and state.has(consumption.state_key) else None
            if value is None:
                return PreparedRequest(
                    method=endpoint.method, url=path, error_type="missing_path_param",
                    error_detail=f"No value available for required path parameter '{{{param.name}}}'.",
                )
            if consumption and consumption.state_key.endswith("_id") and state.provenance(consumption.state_key) != "target_api":
                return PreparedRequest(
                    method=endpoint.method, url=path, error_type="invalid_reference",
                    error_detail=f"Path parameter '{param.name}' is not from a target API response.",
                )
            path = path.replace(f"{{{param.name}}}", str(value))

        query: dict[str, Any] = {}
        for param in endpoint.parameters:
            if param.location != "query":
                continue
            consumption = next((c for c in step.consumes if c.location == "query_parameter" and c.param_name == param.name), None)
            if consumption is None:
                continue
            if not state.has(consumption.state_key):
                if consumption.required:
                    return PreparedRequest(
                        method=endpoint.method,
                        url=path,
                        error_type="missing_state_value",
                        error_detail=f"Required query value '{consumption.state_key}' is unavailable.",
                    )
                continue
            if consumption.state_key.endswith("_id") and state.provenance(consumption.state_key) != "target_api":
                return PreparedRequest(
                    method=endpoint.method,
                    url=path,
                    error_type="invalid_reference",
                    error_detail=f"Query parameter '{param.name}' is not from a target API response.",
                )
            query[param.name] = state.get(consumption.state_key)

        headers, auth_query, error_type, error_detail = self._build_auth(endpoint, state)
        query.update(auth_query)
        if error_type is not None:
            return PreparedRequest(method=endpoint.method, url=path, error_type=error_type, error_detail=error_detail)

        json_body, data_selections, body_error, body_error_detail = self._build_body(
            endpoint, step, state, workflow
        )
        if body_error is not None:
            return PreparedRequest(
                method=endpoint.method,
                url=path,
                error_type=body_error,
                error_detail=body_error_detail,
                data_selections=data_selections,
            )
        if json_body is not None:
            headers.setdefault("Content-Type", "application/json")

        return PreparedRequest(
            method=endpoint.method,
            url=path,
            headers=headers,
            query_params=query,
            json_body=json_body,
            data_selections=data_selections,
        )
