"""FastAPI application skeleton for the hosted InternshipWatch service (Phase 3).

Only ``GET /health`` is implemented. The company and keyword routes are
stubs that return ``501 Not Implemented`` until Supabase auth and storage are
wired in (see PHASE3_PLAN.md). No credentials are needed to run this.

Run from the project root::

    uvicorn api.main:app --reload
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

__version__ = "0.1.0"

app = FastAPI(
    title="InternshipWatch API",
    version=__version__,
    description="Backend for the hosted InternshipWatch service (Phase 3 skeleton).",
)


class CompanyIn(BaseModel):
    """Request body for adding a company to watch."""

    company_name: str = Field(..., min_length=1, examples=["Stripe"])
    url: str = Field(..., min_length=1, examples=["https://boards.greenhouse.io/stripe"])


class KeywordIn(BaseModel):
    """Request body for adding a keyword to match against job titles."""

    keyword: str = Field(..., min_length=1, examples=["intern"])


def _not_implemented(feature: str) -> HTTPException:
    """Build the 501 error returned by stub endpoints."""
    return HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=f"{feature} is not implemented yet (Phase 3 skeleton).",
    )


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Liveness check: report that the API is up and its version."""
    return {"status": "ok", "version": __version__}


@app.post("/companies", status_code=status.HTTP_201_CREATED, tags=["companies"])
def create_company(company: CompanyIn) -> dict:
    """Add a company to the current user's watch list (stub)."""
    raise _not_implemented("Adding companies")


@app.get("/companies", tags=["companies"])
def list_companies() -> list[dict]:
    """List the current user's watched companies (stub)."""
    raise _not_implemented("Listing companies")


@app.delete("/companies/{company_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["companies"])
def delete_company(company_id: int) -> None:
    """Remove a company from the current user's watch list (stub)."""
    raise _not_implemented("Deleting companies")


@app.post("/keywords", status_code=status.HTTP_201_CREATED, tags=["keywords"])
def create_keyword(keyword: KeywordIn) -> dict:
    """Add a keyword for the current user (stub)."""
    raise _not_implemented("Adding keywords")


@app.get("/keywords", tags=["keywords"])
def list_keywords() -> list[dict]:
    """List the current user's keywords (stub)."""
    raise _not_implemented("Listing keywords")
