/**
 * Client 2026-12-03: the labels on a property photo must be readable, and the card must say the
 * property can be exited (it was missing on PropShare).
 */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect } from "vitest";
import PropertyGrid from "./PropertyGrid";
import { AuthLogo } from "@/components/layout/AuthLogo";
import type { Property } from "@/pages/Marketplace";

const card = (over: Partial<Property> = {}): Property => ({
  id: "p1",
  slug: "p1",
  title: "Marina Loft",
  location: "Dubai",
  country: "AE",
  city: "Dubai",
  image: "",
  price: 1000000,
  minInvestment: 100,
  yield: 7,
  funded: 10,
  type: "apartment",
  status: "open",
  propertyStatus: "construction",
  ownershipModel: "installment",
  investors: 3,
  daysLeft: 0,
  developer: "Dev",
  ...over,
});

describe("labels on a property photo", () => {
  it.each(["grid", "list"] as const)("the %s card says the property can be exited", (viewMode) => {
    render(
      <MemoryRouter>
        <PropertyGrid properties={[card()]} viewMode={viewMode} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Exit Eligible")).toBeInTheDocument();
  });

  it("every label on the photo is solid, never see-through", () => {
    const { container } = render(
      <MemoryRouter>
        <PropertyGrid properties={[card()]} viewMode="grid" />
      </MemoryRouter>,
    );
    const model = screen.getByText("INSTALLMENT");
    const building = screen.getByText("UNDER CONSTRUCTION");
    const exit = screen.getByText("Exit Eligible");
    for (const el of [model, building, exit]) {
      expect(el.className).not.toMatch(/bg-[a-z-]+\/(10|80)\b/);
      expect(el.className).toMatch(/shadow-md/);
    }
    expect(container.querySelector(".bg-gradient-to-b")).not.toBeNull();
  });
});

describe("account pages", () => {
  it("show the real logo, not a letter in a square", () => {
    render(
      <MemoryRouter>
        <AuthLogo />
      </MemoryRouter>,
    );
    const img = screen.getByRole("img", { name: "Capimax PropShare" });
    expect(img.getAttribute("src")).toBe("/capimax-logo.png");
  });
});
