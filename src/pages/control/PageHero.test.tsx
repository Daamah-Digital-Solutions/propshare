import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect } from "vitest";
import { PageHero } from "./PageHero";

const iconOf = (c: HTMLElement) => c.querySelector("[data-page-hero] svg")?.getAttribute("class") ?? "";

describe("PageHero", () => {
  it("shows the page heading on the banner with the menu icon of the page, sub-pages included", () => {
    const { container, getByRole } = render(
      <MemoryRouter initialEntries={["/control-center/investors/u9"]}>
        <PageHero>
          <h1>Investors</h1>
        </PageHero>
      </MemoryRouter>,
    );
    expect(getByRole("heading", { name: "Investors" }).closest("[data-page-hero]")).toBeTruthy();
    expect(iconOf(container)).toContain("lucide-users");
  });

  it("takes the longest menu path, and has no icon outside a router", () => {
    const routed = render(
      <MemoryRouter initialEntries={["/control-center/differences"]}>
        <PageHero>
          <h1>Money differences</h1>
        </PageHero>
      </MemoryRouter>,
    );
    expect(iconOf(routed.container)).toContain("lucide-scale");
    const bare = render(
      <PageHero>
        <h1>Audit log</h1>
      </PageHero>,
    );
    expect(bare.container.querySelector("[data-page-hero] svg")).toBeNull();
  });

  it("gives a page with no menu entry the icon of the entry it belongs to", () => {
    const { container } = render(
      <MemoryRouter initialEntries={["/control-center/developers/d1"]}>
        <PageHero>
          <h1>Developer</h1>
        </PageHero>
      </MemoryRouter>,
    );
    expect(iconOf(container)).toContain("lucide-building2");
  });
});
