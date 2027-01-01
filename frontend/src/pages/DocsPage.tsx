import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import { Link, useLocation, useParams } from "react-router-dom";
import remarkGfm from "remark-gfm";

import { api } from "../api/client";
import type { DocContent, DocIndexEntry } from "../api/types";
import { errorToMessage, slugifyHeading } from "../utils/format";

interface TocItem {
  id: string;
  text: string;
  level: number;
}

function stripInlineMarkdown(text: string): string {
  return text
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[*_~]/g, "")
    .trim();
}

function extractToc(markdown: string): TocItem[] {
  const items: TocItem[] = [];
  let inFence = false;
  const lines = markdown.split(/\r?\n/);
  lines.forEach((line, index) => {
    const trimmed = line.trim();
    if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
      inFence = !inFence;
      return;
    }
    if (inFence) return;
    const match = line.match(/^(#{1,4})\s+(.+?)\s*#*\s*$/);
    if (!match) return;
    const level = match[1].length;
    const text = stripInlineMarkdown(match[2]);
    if (!text) return;
    const id = slugifyHeading(text) || `section-${index + 1}`;
    items.push({ id, text, level });
  });
  return items;
}

function nodeText(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map((child) => nodeText(child)).join("");
  if (typeof node === "object" && "props" in node) {
    const props = (node as { props?: { children?: ReactNode } }).props;
    return nodeText(props?.children);
  }
  return "";
}

function headingId(children: ReactNode): string {
  return slugifyHeading(nodeText(children)) || "section";
}

const MARKDOWN_COMPONENTS: Components = {
  h1: ({ children }) => <h1 id={headingId(children)}>{children}</h1>,
  h2: ({ children }) => <h2 id={headingId(children)}>{children}</h2>,
  h3: ({ children }) => <h3 id={headingId(children)}>{children}</h3>,
  h4: ({ children }) => <h4 id={headingId(children)}>{children}</h4>,
  a: ({ href, children }) => {
    if (href && href.startsWith("/")) {
      return <Link to={href}>{children}</Link>;
    }
    if (href && /^https?:\/\//i.test(href)) {
      return (
        <a href={href} target="_blank" rel="noreferrer noopener">
          {children}
        </a>
      );
    }
    return <a href={href}>{children}</a>;
  },
  table: ({ children }) => (
    <div className="table-wrap">
      <table>{children}</table>
    </div>
  ),
};

const AI_DISCLAIMER = (
  <>
    <strong>AI disclaimer:</strong> The code in this project was written and tested by AI —
    DeepSeek V4.1 Flash, GLM-5.2, and Hy4.1 Flash — with architecture review passes, and has not
    been thoroughly reviewed or tested by hand. It works for the maintainer's setup, but it may
    have bugs or security issues, so please look it over before running it on your own server.
  </>
);

export default function DocsPage() {
  const { slug: routeSlug } = useParams<{ slug?: string }>();
  const [docs, setDocs] = useState<DocIndexEntry[]>([]);
  const [docsLoading, setDocsLoading] = useState(true);
  const [docsError, setDocsError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [contentCache, setContentCache] = useState<Record<string, DocContent>>({});
  const [docLoading, setDocLoading] = useState(false);
  const [docError, setDocError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const cacheRef = useRef<Record<string, DocContent>>({});

  const loadDocs = useCallback(async () => {
    setDocsLoading(true);
    try {
      const list = await api.listDocs();
      setDocs(list);
      setDocsError(null);
    } catch (caught) {
      setDocsError(errorToMessage(caught));
    } finally {
      setDocsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  const selectedSlug = useMemo(() => {
    if (routeSlug) return routeSlug;
    if (docs.some((entry) => entry.slug === "index")) return "index";
    return docs[0]?.slug || "";
  }, [routeSlug, docs]);

  const storeDoc = useCallback((slug: string, doc: DocContent) => {
    if (cacheRef.current[slug]) return;
    const next = { ...cacheRef.current, [slug]: doc };
    cacheRef.current = next;
    setContentCache(next);
  }, []);

  useEffect(() => {
    if (!selectedSlug) return;
    if (cacheRef.current[selectedSlug]) {
      setDocLoading(false);
      setDocError(null);
      return;
    }
    let cancelled = false;
    setDocLoading(true);
    setDocError(null);
    api
      .getDoc(selectedSlug)
      .then((doc) => {
        if (cancelled) return;
        storeDoc(selectedSlug, doc);
        setDocError(null);
      })
      .catch((caught) => {
        if (cancelled) return;
        setDocError(errorToMessage(caught));
      })
      .finally(() => {
        if (!cancelled) setDocLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedSlug, reloadToken, storeDoc]);

  useEffect(() => {
    if (!query.trim() || docs.length === 0) return;
    const missing = docs.filter((entry) => !cacheRef.current[entry.slug]);
    if (missing.length === 0) return;
    let cancelled = false;
    void Promise.allSettled(
      missing.map(async (entry) => {
        try {
          const doc = await api.getDoc(entry.slug);
          if (!cancelled) storeDoc(entry.slug, doc);
        } catch {
          // Individual document failures are surfaced when that document is opened.
        }
      }),
    );
    return () => {
      cancelled = true;
    };
  }, [query, docs, storeDoc]);

  const normalizedQuery = query.trim().toLowerCase();

  const filteredDocs = useMemo(() => {
    if (!normalizedQuery) return docs;
    return docs.filter((entry) => {
      const doc = contentCache[entry.slug];
      const haystack = [
        entry.title,
        entry.slug,
        entry.section || "",
        doc?.title || "",
        doc?.markdown || "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(normalizedQuery);
    });
  }, [docs, contentCache, normalizedQuery]);

  const groupedDocs = useMemo(() => {
    const groups = new Map<string, DocIndexEntry[]>();
    for (const entry of filteredDocs) {
      const key = entry.section || "Documentation";
      const existing = groups.get(key);
      if (existing) existing.push(entry);
      else groups.set(key, [entry]);
    }
    return Array.from(groups.entries());
  }, [filteredDocs]);

  const doc = selectedSlug ? contentCache[selectedSlug] : undefined;
  const markdown = doc?.markdown || "";
  const toc = useMemo(() => extractToc(markdown), [markdown]);
  const location = useLocation();

  useEffect(() => {
    const hash = location.hash.slice(1);
    if (!hash || !markdown || docs.length === 0) return;
    let id: string;
    try {
      id = decodeURIComponent(hash);
    } catch {
      return;
    }
    const frame = requestAnimationFrame(() => {
      document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    return () => cancelAnimationFrame(frame);
  }, [location.hash, markdown, selectedSlug, docs.length]);
  const isIndexDoc =
    selectedSlug === "index" || selectedSlug === "index.md" || (!routeSlug && selectedSlug === "index");
  const showDisclaimer =
    isIndexDoc && markdown.length > 0 && !/DeepSeek V4\.1 Flash/i.test(markdown);
  const searchingContent =
    Boolean(normalizedQuery) && docs.some((entry) => !contentCache[entry.slug]);

  return (
    <div className="page docs-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Help & reference</p>
          <h1>Documentation</h1>
          <p className="muted">
            Search, browse and read the in-app guides. Everything is bundled with usherr — no
            external site required.
          </p>
        </div>
      </div>

      {docsLoading && docs.length === 0 && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>Loading documentation…</span>
        </div>
      )}

      {docsError && (
        <div className="banner banner-error" role="alert">
          <span>{docsError}</span>
          <button
            type="button"
            className="btn btn-secondary btn-small"
            onClick={() => void loadDocs()}
          >
            Retry
          </button>
        </div>
      )}

      {!docsLoading && !docsError && docs.length === 0 && (
        <div className="card">
          <p className="muted">No documentation files are available.</p>
        </div>
      )}

      {docs.length > 0 && (
        <div className="docs-layout">
          <aside className="card docs-sidebar" aria-label="Documentation navigation">
            <div className="field">
              <label className="setting-label" htmlFor="docs-search">
                Search documentation
              </label>
              <div className="input-row">
                <input
                  id="docs-search"
                  className="input"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search titles and content…"
                />
                {query && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    onClick={() => setQuery("")}
                  >
                    Clear
                  </button>
                )}
              </div>
              {searchingContent && (
                <p className="help-text" role="status">
                  Searching document contents…
                </p>
              )}
            </div>

            <nav className="docs-nav" aria-label="Documentation pages">
              {groupedDocs.length === 0 ? (
                <p className="muted">No documents match “{query}”.</p>
              ) : (
                groupedDocs.map(([section, entries]) => (
                  <div className="docs-nav-group" key={section}>
                    <span className="docs-nav-section">{section}</span>
                    {entries.map((entry) => (
                      <Link
                        key={entry.slug}
                        to={`/docs/${entry.slug}`}
                        className={`docs-nav-link ${
                          selectedSlug === entry.slug ? "docs-nav-link-active" : ""
                        }`}
                        aria-current={selectedSlug === entry.slug ? "page" : undefined}
                      >
                        {entry.title}
                      </Link>
                    ))}
                  </div>
                ))
              )}
            </nav>
          </aside>

          <article className="card docs-content" aria-label="Document content">
            {docLoading && !doc && (
              <div className="loading-row">
                <div className="spinner" aria-hidden="true" />
                <span>Loading document…</span>
              </div>
            )}
            {docError && !doc && (
              <div className="banner banner-error" role="alert">
                <span>{docError}</span>
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  onClick={() => setReloadToken((value) => value + 1)}
                >
                  Retry
                </button>
              </div>
            )}
            {!selectedSlug && (
              <p className="muted">Select a document from the sidebar.</p>
            )}
            {doc && (
              <>
                <div className="docs-doc-title">
                  <p className="eyebrow">Documentation</p>
                  <h2>{doc.title || selectedSlug}</h2>
                </div>

                {showDisclaimer && (
                  <div className="banner banner-warn ai-disclaimer" role="note">
                    {AI_DISCLAIMER}
                  </div>
                )}

                {toc.length > 0 && (
                  <nav className="docs-toc" aria-label="On this page">
                    <h3>On this page</h3>
                    <ul>
                      {toc.map((item) => (
                        <li key={item.id} className={`toc-level-${item.level}`}>
                          <a href={`#${item.id}`}>{item.text}</a>
                        </li>
                      ))}
                    </ul>
                  </nav>
                )}

                <div className="markdown-body">
                  <ReactMarkdown
                    remarkPlugins={[remarkGfm]}
                    components={MARKDOWN_COMPONENTS}
                  >
                    {markdown}
                  </ReactMarkdown>
                </div>
              </>
            )}
          </article>
        </div>
      )}
    </div>
  );
}
