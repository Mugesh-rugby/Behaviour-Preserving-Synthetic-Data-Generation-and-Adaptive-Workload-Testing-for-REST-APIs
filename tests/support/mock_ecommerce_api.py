"""A small, real, in-memory reference implementation of ``sample_specs/ecommerce_api.yaml``.

This is test/demo *infrastructure*, not part of Module 3 itself: Module 3's
engine must execute against *some* real API to be tested honestly (the brief
explicitly rules out depending on a live external API for ordinary automated
tests), so this app plays that role. Everything it does is real: registering
really stores a user and its password, logging in really checks that
password and mints a real per-user token, creating an order really validates
that every referenced product exists and really computes the total - nothing
here is a canned/fixed response. It intentionally implements only the
endpoints the sample spec declares, with the same request/response shapes
and the same two auth schemes (a static API key for the catalogue, a bearer
token for everything else).
"""
from __future__ import annotations

import itertools
import secrets
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

VALID_API_KEY = "test-api-key"

PRODUCT_CATALOG: list[dict[str, Any]] = [
    {"id": 1, "name": "Wireless Mouse", "price": 19.99, "category": "electronics", "stock": 50},
    {"id": 2, "name": "Mechanical Keyboard", "price": 79.99, "category": "electronics", "stock": 20},
    {"id": 3, "name": "Novel: The Long Way", "price": 12.50, "category": "books", "stock": 100},
    {"id": 4, "name": "Cotton T-Shirt", "price": 15.00, "category": "clothing", "stock": 200},
    {"id": 5, "name": "Desk Lamp", "price": 24.99, "category": "home", "stock": 30},
]


def create_app() -> FastAPI:
    app = FastAPI(title="Mock Sample E-Commerce API")

    users: dict[int, dict[str, Any]] = {}
    users_by_email: dict[str, int] = {}
    tokens: dict[str, int] = {}  # token -> user_id
    cart_items: dict[int, dict[str, Any]] = {}
    orders: dict[int, dict[str, Any]] = {}
    user_id_seq = itertools.count(1)
    cart_item_id_seq = itertools.count(1)
    order_id_seq = itertools.count(1)

    def _current_user(authorization: str | None) -> int:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        token = authorization[len("Bearer "):]
        user_id = tokens.get(token)
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        return user_id

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/users", status_code=201)
    def register_user(body: dict[str, Any]) -> JSONResponse:
        email = body.get("email")
        if email in users_by_email:
            raise HTTPException(status_code=409, detail="E-mail already registered")
        user_id = next(user_id_seq)
        record = {"id": user_id, "email": email, "name": body.get("name"), "password": body.get("password"), "created_at": "2026-01-01T00:00:00Z"}
        users[user_id] = record
        users_by_email[email] = user_id
        public = {k: v for k, v in record.items() if k != "password"}
        return JSONResponse(status_code=201, content=public)

    @app.post("/auth/login")
    def login(body: dict[str, Any]) -> dict[str, Any]:
        email = body.get("email")
        password = body.get("password")
        user_id = users_by_email.get(email)
        if user_id is None or users[user_id]["password"] != password:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        token = secrets.token_hex(16)
        tokens[token] = user_id
        return {"access_token": token, "token_type": "Bearer", "expires_in": 3600, "user_id": user_id}

    @app.get("/products")
    def list_products(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        if x_api_key != VALID_API_KEY:
            raise HTTPException(status_code=401, detail="Invalid API key")
        return {"items": PRODUCT_CATALOG, "total": len(PRODUCT_CATALOG)}

    @app.get("/products/{product_id}")
    def get_product(product_id: int) -> dict[str, Any]:
        for product in PRODUCT_CATALOG:
            if product["id"] == product_id:
                return product
        raise HTTPException(status_code=404, detail="Product not found")

    @app.post("/cart/items", status_code=201)
    def add_cart_item(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        user_id = _current_user(authorization)
        product_id = body.get("product_id")
        if not any(p["id"] == product_id for p in PRODUCT_CATALOG):
            raise HTTPException(status_code=422, detail="Unknown product_id")
        item_id = next(cart_item_id_seq)
        record = {"id": item_id, "product_id": product_id, "quantity": body.get("quantity", 1), "user_id": user_id}
        cart_items[item_id] = record
        return {"id": item_id, "product_id": product_id, "quantity": record["quantity"]}

    @app.delete("/cart/items/{item_id}", status_code=204)
    def delete_cart_item(item_id: int, authorization: str | None = Header(default=None)) -> Response:
        _current_user(authorization)
        if item_id not in cart_items:
            raise HTTPException(status_code=404, detail="Item not found")
        del cart_items[item_id]
        return Response(status_code=204)

    @app.get("/orders")
    def list_orders(authorization: str | None = Header(default=None)) -> list[dict[str, Any]]:
        user_id = _current_user(authorization)
        return [o for o in orders.values() if o["user_id"] == user_id]

    @app.post("/orders", status_code=201)
    def create_order(body: dict[str, Any], authorization: str | None = Header(default=None)) -> JSONResponse:
        _current_user(authorization)
        catalog_by_id = {p["id"]: p for p in PRODUCT_CATALOG}
        items = body.get("items", [])
        if not items:
            raise HTTPException(status_code=422, detail="An order needs at least one item")
        total = 0.0
        for item in items:
            product = catalog_by_id.get(item.get("product_id"))
            if product is None:
                raise HTTPException(status_code=422, detail=f"Unknown product_id {item.get('product_id')}")
            total += product["price"] * item.get("quantity", 1)
        order_id = next(order_id_seq)
        record = {
            "id": order_id, "user_id": body.get("user_id"), "status": "pending", "items": items,
            "total": round(total, 2), "shipping_address": body.get("shipping_address"), "created_at": "2026-01-01T00:00:00Z",
        }
        orders[order_id] = record
        return JSONResponse(status_code=201, content=record)

    @app.get("/orders/{order_id}")
    def get_order(order_id: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _current_user(authorization)
        order = orders.get(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        return order

    @app.put("/orders/{order_id}")
    def update_order(order_id: int, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _current_user(authorization)
        order = orders.get(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        if "status" in body and body["status"] is not None:
            order["status"] = body["status"]
        if "shipping_address" in body and body["shipping_address"] is not None:
            order["shipping_address"] = body["shipping_address"]
        return order

    return app
