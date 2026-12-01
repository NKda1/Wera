import { cn } from "@/lib/ui/cn";
import { SECTIONS, type SectionId } from "../_lib/editor";

/** The sections, sticky beside the form from `lg` and across its top below it (CV-12). A click opens
 *  the section and scrolls to it; an amber dot marks unsaved changes. "Preview" appears where the
 *  preview is stacked under the form rather than beside it. */
export function SideMenu({
  open,
  dirty,
  onGo,
  onAll,
  allOpen,
  preview,
}: {
  open: Set<SectionId>;
  dirty: Set<SectionId>;
  onGo: (id: SectionId) => void;
  onAll: (open: boolean) => void;
  allOpen: boolean;
  preview: boolean;
}) {
  const item =
    "flex min-h-11 shrink-0 items-center gap-2 rounded-control px-3 text-[14px] font-semibold whitespace-nowrap hover:bg-mint-100 focus-visible:outline-2 focus-visible:outline-forest-700 lg:min-h-10 lg:w-full";
  return (
    <nav
      aria-label="CV sections"
      className="sticky top-14 z-10 -mx-4 border-b border-line bg-mint-50/95 px-4 py-1.5 backdrop-blur sm:-mx-10 sm:px-10 lg:top-6 lg:mx-0 lg:self-start lg:border-0 lg:bg-transparent lg:p-0 lg:backdrop-blur-none"
    >
      <ul className="flex gap-1 overflow-x-auto lg:flex-col lg:overflow-visible">
        {SECTIONS.map((s) => (
          <li key={s.id}>
            <a
              href={`#sec-${s.id}`}
              onClick={(e) => {
                e.preventDefault();
                onGo(s.id);
              }}
              aria-current={open.has(s.id) ? "true" : undefined}
              className={cn(item, open.has(s.id) ? "text-forest-900" : "text-ink-2")}
            >
              {s.label}
              {dirty.has(s.id) ? (
                <>
                  <span className="size-1.5 rounded-dot bg-amber-500" aria-hidden="true" />
                  <span className="sr-only">(unsaved)</span>
                </>
              ) : null}
            </a>
          </li>
        ))}
        {preview ? (
          <li className="xl:hidden">
            <a href="#cv-preview" className={cn(item, "text-ink-2")}>
              Preview
            </a>
          </li>
        ) : null}
        <li className="lg:mt-2 lg:border-t lg:border-line lg:pt-2">
          <button type="button" onClick={() => onAll(!allOpen)} className={cn(item, "text-forest-700")}>
            {allOpen ? "Collapse all" : "Expand all"}
          </button>
        </li>
      </ul>
    </nav>
  );
}
