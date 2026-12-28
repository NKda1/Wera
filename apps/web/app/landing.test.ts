// 20 Dec (Phase 2, Task 9; Phase 1 minor #8): the landing page's landmarks. `main` wrapped only the hero,
// and the footer sat inside the closing call-to-action section, so it wasn't the page's footer.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/server/env", () => ({ hostedMode: () => true }));
vi.mock("@/lib/server/account", () => ({ currentAccount: async () => null }));
vi.mock("next/navigation", () => ({ redirect: () => { throw new Error("redirected"); } }));
vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: { href: string; children: unknown }) => ({ $$typeof: Symbol.for("react.transitional.element"), type: "a", key: null, ref: null, props: { href, children, ...rest }, _owner: null, _store: {} }) }));

const { default: Landing } = await import("./page");

describe("the landing page's landmarks", () => {
  it("has one main around the content and a footer outside every section", async () => {
    const html = renderToStaticMarkup(await Landing());
    expect(html.match(/<main\b/g)).toHaveLength(1);
    const main = html.slice(html.indexOf("<main"), html.indexOf("</main>"));
    expect(main).toContain('id="what"');
    expect(main).toContain('id="cta-title"');
    const footer = html.indexOf("<footer");
    expect(footer).toBeGreaterThan(html.indexOf("</main>"));
    expect(html.lastIndexOf("</section>")).toBeLessThan(footer);
    expect(html).toContain('id="main"'); // the skip link's target, past the header
  });
});
