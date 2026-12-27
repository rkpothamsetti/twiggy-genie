"""The exact shape of REST requests and responses."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, SecretStr, StringConstraints

from app.services.accounts import ProfileInput
from app.services.food_rules import Diet, normalise_diet

DietField = Annotated[
    Diet, BeforeValidator(lambda v: normalise_diet(v) if isinstance(v, str) else v)
]
AllergenWord = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, max_length=254, pattern=r"^[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00]+$"
    ),
]


class EvalProfile(BaseModel):
    """The profile format fixed by the problem statement."""

    diet: DietField
    allergens: list[AllergenWord] = Field(default=[], max_length=20)
    city: str = Field(max_length=40)
    budget: int | None = Field(default=None, gt=0, le=1_000_000)

    def to_input(self) -> ProfileInput:
        return ProfileInput(self.diet, self.allergens, self.city, self.budget)


class ProfileBody(EvalProfile):
    address: str | None = Field(default=None, max_length=300, pattern=r"^[^\x00]*$")
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    def to_input(self) -> ProfileInput:
        return ProfileInput(
            self.diet, self.allergens, self.city, self.budget, self.address, self.lat, self.lng
        )


class SignupBody(BaseModel):
    email: Email
    password: SecretStr = Field(min_length=10, max_length=128)
    profile: ProfileBody


class LoginBody(BaseModel):
    email: Email
    password: SecretStr = Field(max_length=128)


class ProfileOut(BaseModel):
    diet: Diet
    allergens: list[str]
    unverified_allergens: list[str]
    city: str
    address: str | None
    lat: float
    lng: float
    budget: int | None


class AddressBody(BaseModel):
    """A spot from the list, the user's own words, or both."""

    spot: str | None = Field(default=None, max_length=40)
    details: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00-\x1f]*$")
    ] = ""


class SpotOut(BaseModel):
    id: str
    name: str
    area: str


class AddressOut(BaseModel):
    city: str
    address: str | None
    spot: str | None
    details: str
    spots: list[SpotOut]


class TokenOut(BaseModel):
    token: str


class TokenInfo(BaseModel):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
