"""Run one persona's workflow, end to end, against the target API (Features 3, 6, 7, 8).

One call to :meth:`WorkflowExecutor.run_once` is one simulated user session:
build the workflow, then for each step - think, build the request, send it,
extract whatever its real dependency edges say it produces, and either move
to the next step or stop (failure, or a deliberate abandonment). Nothing here
invents a success: a step is only ever marked successful because
``ApiClient`` actually got a 2xx/3xx response and (if required) the stated
identifier was actually present in it.
"""
from __future__ import annotations

import random
import time

from app.models.api_models import AnalysisResult
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.value_generators import ValueGenerator
from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.behaviour_model import BehaviourStateMachine
from app.module3_behaviour_engine.config import PersonaConfig, SimulationConfig
from app.module3_behaviour_engine.dependency_processor import DependencyGraph
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module3_behaviour_engine.models import WorkflowExecutionResult
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver
from app.module3_behaviour_engine.request_builder import REQUEST_BODY_STATE_PREFIX, RequestBuilder
from app.module3_behaviour_engine.state_manager import StateManager
from app.module3_behaviour_engine.workflow_builder import build_workflow


class WorkflowExecutor:
    def __init__(
        self,
        result: AnalysisResult,
        graph: DependencyGraph,
        config: SimulationConfig,
        api_client: ApiClient,
        dataset: DatasetSource | None = None,
        seed: int | None = None,
        record_selector: DatasetRecordSelector | None = None,
    ) -> None:
        self.result = result
        self.graph = graph
        self.config = config
        self.api_client = api_client
        self.dataset = dataset
        self.record_selector = record_selector or DatasetRecordSelector(
            dataset,
            seed if seed is not None else config.seed,
            config.product_selection_mode,
        )
        self.resolver = PersonaRoleResolver(graph, config)
        self._rng = random.Random(seed if seed is not None else config.seed)
        value_gen_config = GenerationConfig(seed=seed if seed is not None else config.seed)
        self.request_builder = RequestBuilder(
            result, ValueGenerator(value_gen_config), config, dataset, self.record_selector
        )

    def run_once(self, persona: PersonaConfig) -> WorkflowExecutionResult:
        build_result = build_workflow(persona, self.graph, self.config, self.resolver)
        workflow = build_result.workflow
        state = StateManager()
        machine = BehaviourStateMachine()

        planned_steps = workflow.operation_keys()
        has_cart_step = any(s.resource_entity in {"cart_item", "item"} for s in workflow.steps)
        execution = WorkflowExecutionResult(persona_name=persona.name, workflow_steps=planned_steps)
        start = time.perf_counter()

        for index, step in enumerate(workflow.steps):
            is_last = index == len(workflow.steps) - 1
            if (
                persona.abandon_after_state is None
                and is_last
                and persona.continue_probability < 1.0
                and machine.can_abandon_here()
            ):
                if self._rng.random() >= persona.continue_probability:
                    machine.abandon()
                    execution.abandoned = True
                    execution.abandonment_reason = "Persona stopped before the final optional workflow step."
                    execution.skipped_steps = planned_steps[index:]
                    break

            if persona.think_time_max_seconds > 0:
                time.sleep(self._rng.uniform(persona.think_time_min_seconds, persona.think_time_max_seconds))

            endpoint = self.graph.endpoint(step.operation_key)
            assert endpoint is not None  # workflow_builder only ever emits real operation_keys
            prepared = self.request_builder.build(step, endpoint, state, workflow)
            if prepared.json_body is not None:
                state.set(f"{REQUEST_BODY_STATE_PREFIX}{step.operation_key}", prepared.json_body)

            request_result, response_json = self.api_client.send(step.operation_key, prepared)
            if request_result.sent:
                execution.executed_steps.append(step.operation_key)

            selected_product_index: int | None = None
            if (
                request_result.http_success
                and step.operation_kind == "list"
                and step.resource_entity == "product"
                and isinstance(response_json, dict)
            ):
                products = response_json.get("items")
                if isinstance(products, list):
                    if has_cart_step and self.dataset is not None and "cart_item" in self.dataset.entity_names:
                        selection = self.record_selector.select_record_with_related(
                            "product", "cart_item", "product_id"
                        )
                    else:
                        selection = self.record_selector.select_record("product")
                    if selection is not None:
                        state.set("__dataset_record::product", selection.record)
                        primary_key = self.dataset.primary_keys.get("product", []) if self.dataset else []
                        source_id = selection.record.get(primary_key[0]) if primary_key else None
                        selected_product_index = selection.index % len(products) if products else None
                        request_result.data_selections["product"] = {
                            "source": "module2",
                            "synthetic_record_id": source_id,
                        }
                    elif products:
                        selected_product_index = self.record_selector.select_live_index(len(products))
                    product_ids = [
                        product["id"]
                        for product in products
                        if isinstance(product, dict) and product.get("id") is not None
                    ]
                    state.set("api_product_ids", product_ids, provenance="target_api")
                    if selected_product_index is not None and selected_product_index < len(products):
                        selected_product = products[selected_product_index]
                        if isinstance(selected_product, dict) and selected_product.get("id") is not None:
                            state.set("product_id", selected_product["id"], provenance="target_api")
                            request_result.data_selections.setdefault("product", {})[
                                "target_api_id"
                            ] = selected_product["id"]

            if request_result.success:
                for extraction in step.extracts:
                    array_index = (
                        selected_product_index
                        if extraction.state_key == "product_id" and selected_product_index is not None
                        else 0
                    )
                    ok = state.extract_from_response(
                        response_json,
                        extraction.state_key,
                        extraction.source_path,
                        array_index=array_index,
                    )
                    if ok:
                        request_result.extracted[extraction.state_key] = state.get(extraction.state_key)
                    else:
                        request_result.extraction_failures.append(extraction.state_key)
                        if extraction.required:
                            request_result.success = False
                            request_result.error_type = request_result.error_type or "extraction_failed"
                            request_result.error_detail = f"Required identifier '{extraction.state_key}' could not be extracted from the response."

            execution.request_results.append(request_result)

            if not request_result.success:
                execution.failed = True
                execution.failure_reason = f"{step.operation_key}: {request_result.error_type} - {request_result.error_detail}"
                machine.fail()
                execution.skipped_steps = planned_steps[index + 1:]
                break

            assert step.target_state is not None
            machine.state = step.target_state
            if step.resource_entity == "item" and prepared.json_body is not None:
                product_id = prepared.json_body.get("product_id")
                if product_id is not None:
                    cart_product_ids = state.get("cart_product_ids", [])
                    state.set("cart_product_ids", [*cart_product_ids, product_id], provenance="target_api")

            if (
                persona.abandon_after_state is not None
                and machine.state == persona.abandon_after_state
                and index < len(workflow.steps) - 1
                and self._rng.random() >= persona.continue_probability
            ):
                machine.abandon()
                execution.abandoned = True
                execution.abandonment_reason = (
                    f"Persona stopped after reaching state '{persona.abandon_after_state.value}'."
                )
                execution.skipped_steps = planned_steps[index + 1:]
                break

            if (
                step.operation_kind == "create"
                and step.resource_entity == "item"
                and state.has("cart_product_ids")
            ):
                product_ids = state.get("api_product_ids", [])
                cart_product_ids = state.get("cart_product_ids", [])
                if product_ids and len(cart_product_ids) < len(product_ids):
                    next_product_id = self.record_selector.select_live_value(
                        product_ids, excluded=set(cart_product_ids)
                    )
                    state.set("product_id", next_product_id, provenance="target_api")
                    if self.dataset is not None and "product" in self.dataset.entity_names:
                        if "cart_item" in self.dataset.entity_names:
                            next_selection = self.record_selector.select_record_with_related(
                                "product", "cart_item", "product_id"
                            )
                        else:
                            next_selection = self.record_selector.select_record("product")
                        if next_selection is not None:
                            state.set("__dataset_record::product", next_selection.record)

        if not workflow.steps:
            execution.failed = True
            machine.fail()
            execution.failure_reason = (
                "No steps could be built for this persona: "
                + "; ".join(f"{issue.role} ({issue.reason})" for issue in build_result.skipped_roles)
            )
        elif (
            not execution.failed
            and not execution.abandoned
            and len(execution.request_results) == len(workflow.steps)
            and all(result.success for result in execution.request_results)
        ):
            execution.completed = True

        execution.final_state = machine.state
        execution.total_time_ms = (time.perf_counter() - start) * 1000
        return execution
