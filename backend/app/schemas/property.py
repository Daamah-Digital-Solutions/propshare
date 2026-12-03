"""Property catalog DTOs (Phase 3).

Money/metric fields are returned as plain numbers for catalog display (these are
listing attributes, not user balances — the money-rules ledger arrives in Phase
4+). Amounts the client sends on create/update are validated but the SERVER is
authoritative on status (always starts ``draft``), owner_id, funded_amount,
funding_progress and investors_count — the client cannot set those.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.milestone import MilestoneOut

# The 7 ownership models the SPA renders (mirror of the frontend SampleOwnershipModel).
OWNERSHIP_MODELS = (
    "ready-income",
    "installment",
    "future",
    "option",
    "shared-development",
    "ready-portfolio",
    "construction-portfolio",
)


# Image URLs an owner may send: files uploaded through the platform (storage seam) or plain
# http(s) links. Anything else (javascript:, data:, relative tricks) is refused: these URLs are
# rendered on the public page and in the admin review pages.
_IMAGE_PREFIXES = ("/api/v1/files/", "https://", "http://")


def _check_image_urls(urls: list[str] | None) -> list[str] | None:
    if urls is None:
        return urls
    for url in urls:
        if not isinstance(url, str) or not url.startswith(_IMAGE_PREFIXES) or len(url) > 2000:
            raise ValueError("each image must be an uploaded file or an http(s) link")
    return urls


class PropertyCreateIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    property_type: str = Field(min_length=2, max_length=60)
    location: str = Field(min_length=2, max_length=200)
    description: str | None = None
    total_value: float = Field(gt=0)
    unit_price: float = Field(gt=0)
    total_units: int = Field(default=100, gt=0)
    minimum_investment: float = Field(default=500, ge=0)
    target_yield: float | None = Field(default=None, ge=0, le=100)
    expected_completion: dt.date | None = None
    spv_name: str | None = None
    spv_registration: str | None = None
    legal_structure: str | None = None
    # Catalog presentation
    model: str = "ready-income"
    subtitle: str | None = None
    country: str | None = None
    city: str | None = None
    expected_yield: float | None = Field(default=None, ge=0, le=100)
    capital_appreciation: float | None = Field(default=None, ge=-100, le=1000)
    total_return: float | None = Field(default=None, ge=-100, le=1000)
    images: list[str] = Field(default_factory=list)
    # Rich, model-specific content (ownership/investment structure, timeline,
    # scenarios, risks, exit mechanisms, model terms, spv detail, amenities...).
    content: dict = Field(default_factory=dict)

    _images = field_validator("images")(_check_image_urls)


class PropertyUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    property_type: str | None = None
    location: str | None = None
    description: str | None = None
    total_value: float | None = Field(default=None, gt=0)
    unit_price: float | None = Field(default=None, gt=0)
    total_units: int | None = Field(default=None, gt=0)
    minimum_investment: float | None = Field(default=None, ge=0)
    target_yield: float | None = Field(default=None, ge=0, le=100)
    expected_completion: dt.date | None = None
    spv_name: str | None = None
    spv_registration: str | None = None
    legal_structure: str | None = None
    model: str | None = None
    subtitle: str | None = None
    country: str | None = None
    city: str | None = None
    expected_yield: float | None = Field(default=None, ge=0, le=100)
    capital_appreciation: float | None = Field(default=None, ge=-100, le=1000)
    total_return: float | None = Field(default=None, ge=-100, le=1000)
    images: list[str] | None = None
    content: dict | None = None

    _images = field_validator("images")(_check_image_urls)


class PropertyModerateIn(BaseModel):
    reason: str | None = None


class PropertySummaryOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: uuid.UUID
    slug: str | None
    title: str
    subtitle: str | None
    location: str
    country: str | None
    city: str | None
    model: str
    property_type: str
    status: str
    image: str | None
    total_value: float
    minimum_investment: float
    # the CURRENT price of a unit (its history: GET /properties/{id}/prices)
    unit_price: float
    # how an under-construction listing is bought: installments | full | both (ready
    # listings are always paid in full and ignore it)
    offplan_payment: str = "installments"
    # the price the listing was launched at, once the unit price has changed since (else null)
    launch_price: float | None = None
    target_yield: float | None
    expected_yield: float | None
    capital_appreciation: float | None
    total_return: float | None
    funded_amount: float
    funding_progress: float
    # what the listing shows as funded, in percent: the larger of what the admin entered (sold
    # outside the platform) and the units sold on the platform / all its units (0049)
    funded_pct: float = 0.0
    total_units: int
    available_units: int
    investors_count: int
    developer_name: str | None
    # URL key of the developer's public profile (/developers/{slug}); None when unnamed.
    developer_slug: str | None = None


class PricePointOut(BaseModel):
    at: dt.datetime
    price: str
    change_pct: str  # the move this change made (0 for the launch price)
    label: str | None  # a sales phase or stage, when the change opened one
    note: str | None


class PriceHistoryOut(BaseModel):
    """A listing's unit price over time (0034): the launch price, then every recorded
    change. ``change_pct`` is the current price against the launch price."""

    property_id: uuid.UUID
    current_price: str
    launch_price: str
    change_pct: str
    updated_at: dt.datetime | None  # when the price last changed (None = never)
    phase: str | None  # the latest phase a change opened
    points: list[PricePointOut]


class PropertyDetailOut(PropertySummaryOut):
    description: str | None
    images: list[str]
    expected_completion: dt.date | None
    spv_name: str | None
    spv_registration: str | None
    legal_structure: str | None
    fees: dict | None
    content: dict
    owner_id: uuid.UUID | None
    created_at: dt.datetime
    updated_at: dt.datetime
    # Phase 15b — real milestones (replaces the content.timeline blob / fake PropertyTimeline)
    # + the construction % computed from them (no stored scalar that can drift).
    milestones: list[MilestoneOut] = Field(default_factory=list)
    construction_progress: int = 0
    # Owner submission review trail: when it was submitted, the last decision
    # (approved | changes_requested | declined | closed) and the reviewer's note to the owner
    # (cleared when the owner resubmits or the listing is approved).
    submitted_at: dt.datetime | None = None
    review_note: str | None = None
    review_outcome: str | None = None
    reviewed_at: dt.datetime | None = None


class OwnerPropertyOut(PropertyDetailOut):
    """Owner-facing view (all statuses, includes funding stats already above)."""


class PropertyListOut(BaseModel):
    items: list[PropertySummaryOut]
    total: int
    limit: int
    offset: int


class DeveloperStatsOut(BaseModel):
    listings: int
    active: int
    funded: int
    total_raised: float
    investors: int


class DeveloperProfileOut(BaseModel):
    """A developer's public profile: facts entered on its listings + live listing figures."""

    slug: str
    name: str | None
    logo: str | None
    about: str | None
    website: str | None
    rating: float | None
    projects_completed: int | None
    stats: DeveloperStatsOut
    properties: list[PropertySummaryOut]
