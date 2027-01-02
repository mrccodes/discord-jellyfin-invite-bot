import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import ReactMarkdown, { type Components } from "react-markdown";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import remarkGfm from "remark-gfm";

import { api } from "../api/client";
import type { DocContent, DocIndexEntry } from "../api/types";
import { getActiveLocale, getSupportedLocales } from "../i18n";
import { errorToMessage, slugifyHeading } from "../utils/format";

interface TocItem {
  id: string;
  text: string;
  level: number;
}

interface BaseDoc {
  base: string;
  selected: DocIndexEntry;
  english?: DocIndexEntry;
  localized?: DocIndexEntry;
}

const LANG_SUFFIX_RE = /^(.+?)\.([a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*)$/;

function entryLang(entry: DocIndexEntry): string {
  return entry.lang || "en";
}

function entryBase(entry: DocIndexEntry): string {
  return entry.base || entry.slug;
}

function stripLangSuffix(slug: string): string {
  const match = LANG_SUFFIX_RE.exec(slug);
  return match ? match[1] : slug;
}

function sectionLabel(t: TFunction<"docs">, section: string): string {
  switch (section) {
    case "Overview":
      return t("sections.overview");
    case "Getting Started":
      return t("sections.gettingStarted");
    case "Reference":
      return t("sections.reference");
    case "Guides":
      return t("sections.guides");
    case "Documentation":
      return t("sections.documentation");
    default:
      return section;
  }
}

function resolveDocHref(href: string, slugByBase: Map<string, string>): string {
  const match = /^([^?#]*)([?#].*)?$/.exec(href);
  if (!match) return href;
  const path = match[1] ?? href;
  const suffix = match[2] ?? "";
  if (!path.startsWith("/docs/")) return href;
  const rest = path.slice("/docs/".length);
  if (!rest || rest.includes("/")) return href;
  const target = slugByBase.get(rest);
  if (!target) return href;
  return `/docs/${target}${suffix}`;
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

export default function DocsPage() {
  const { t } = useTranslation("docs");
  const activeLocale = getActiveLocale();
  const { slug: routeSlug } = useParams<{ slug?: string }>();
  const location = useLocation();
  const navigate = useNavigate();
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

  const docsByBase = useMemo(() => {
    const groups = new Map<string, DocIndexEntry[]>();
    for (const entry of docs) {
      const base = entryBase(entry);
      const existing = groups.get(base);
      if (existing) existing.push(entry);
      else groups.set(base, [entry]);
    }
    const index = new Map<string, BaseDoc>();
    for (const [base, variants] of groups) {
      const english = variants.find((entry) => entryLang(entry) === "en");
      const localized =
        activeLocale !== "en"
          ? variants.find((entry) => entryLang(entry) === activeLocale)
          : undefined;
      const selected = localized ?? english;
      if (!selected) continue;
      index.set(base, { base, selected, english, localized });
    }
    return index;
  }, [docs, activeLocale]);

  const navDocs = useMemo(
    () => Array.from(docsByBase.values()).map((entry) => entry.selected),
    [docsByBase],
  );

  const slugByBase = useMemo(() => {
    const map = new Map<string, string>();
    for (const [base, entry] of docsByBase) {
      map.set(base, entry.selected.slug);
    }
    return map;
  }, [docsByBase]);

  const selectedSlug = useMemo(() => {
    if (routeSlug) return routeSlug;
    const indexDoc = docsByBase.get("index");
    if (indexDoc) return indexDoc.selected.slug;
    return navDocs[0]?.slug || "";
  }, [routeSlug, docsByBase, navDocs]);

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
    if (!query.trim() || navDocs.length === 0) return;
    const missing = navDocs.filter((entry) => !cacheRef.current[entry.slug]);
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
  }, [query, navDocs, storeDoc]);

  const previousLocaleRef = useRef(activeLocale);
  useEffect(() => {
    if (previousLocaleRef.current === activeLocale) return;
    if (docsLoading && docs.length === 0) return;
    previousLocaleRef.current = activeLocale;
    if (!routeSlug) return;
    const entry = docs.find((candidate) => candidate.slug === routeSlug);
    const base = entry ? entryBase(entry) : stripLangSuffix(routeSlug);
    const variants = docs.filter((candidate) => entryBase(candidate) === base);
    const localized =
      activeLocale !== "en"
        ? variants.find((candidate) => entryLang(candidate) === activeLocale)
        : undefined;
    const english = variants.find((candidate) => entryLang(candidate) === "en");
    const target = localized?.slug ?? english?.slug ?? base;
    if (target && target !== routeSlug) {
      navigate(`/docs/${target}${location.search}`, {
        replace: true,
        state: location.state,
      });
    }
  }, [
    activeLocale,
    docs,
    docsLoading,
    routeSlug,
    navigate,
    location.search,
    location.state,
  ]);

  const normalizedQuery = query.trim().toLowerCase();

  const filteredDocs = useMemo(() => {
    if (!normalizedQuery) return navDocs;
    return navDocs.filter((entry) => {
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
  }, [navDocs, contentCache, normalizedQuery]);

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

  const fallbackLanguage = useMemo(() => {
    const meta = getSupportedLocales().find((locale) => locale.code === activeLocale);
    return meta?.nativeName || activeLocale;
  }, [activeLocale]);

  const fallbackNotice = useMemo(() => {
    if (activeLocale === "en" || !selectedSlug) return false;
    const entry = routeSlug
      ? docs.find((candidate) => candidate.slug === routeSlug)
      : navDocs.find((candidate) => candidate.slug === selectedSlug);
    if (!entry) return false;
    if (entryLang(entry) !== "en") return false;
    const group = docsByBase.get(entryBase(entry));
    if (!group || group.localized) return false;
    return true;
  }, [activeLocale, selectedSlug, routeSlug, docs, navDocs, docsByBase]);

  const markdownComponents = useMemo<Components>(
    () => ({
      h1: ({ children }) => <h1 id={headingId(children)}>{children}</h1>,
      h2: ({ children }) => <h2 id={headingId(children)}>{children}</h2>,
      h3: ({ children }) => <h3 id={headingId(children)}>{children}</h3>,
      h4: ({ children }) => <h4 id={headingId(children)}>{children}</h4>,
      a: ({ href, children }) => {
        if (href && href.startsWith("/")) {
          return <Link to={resolveDocHref(href, slugByBase)}>{children}</Link>;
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
    }),
    [slugByBase],
  );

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
    selectedSlug === "index" ||
    selectedSlug === "index.md" ||
    selectedSlug.startsWith("index.") ||
    (!routeSlug && selectedSlug === "index");
  const showDisclaimer =
    isIndexDoc && markdown.length > 0 && !/DeepSeek V4\.1 Flash/i.test(markdown);
  const searchingContent =
    Boolean(normalizedQuery) && navDocs.some((entry) => !contentCache[entry.slug]);

  return (
    <div className="page docs-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("eyebrow")}</p>
          <h1>{t("title")}</h1>
          <p className="muted">{t("description")}</p>
        </div>
      </div>

      {docsLoading && docs.length === 0 && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>{t("loading")}</span>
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
            {t("actions.retry")}
          </button>
        </div>
      )}

      {!docsLoading && !docsError && docs.length === 0 && (
        <div className="card">
          <p className="muted">{t("empty")}</p>
        </div>
      )}

      {docs.length > 0 && (
        <div className="docs-layout">
          <aside className="card docs-sidebar" aria-label={t("nav.label")}>
            <div className="field">
              <label className="setting-label" htmlFor="docs-search">
                {t("search.label")}
              </label>
              <div className="input-row">
                <input
                  id="docs-search"
                  className="input"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={t("search.placeholder")}
                />
                {query && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    onClick={() => setQuery("")}
                  >
                    {t("actions.clear")}
                  </button>
                )}
              </div>
              {searchingContent && (
                <p className="help-text" role="status">
                  {t("search.searching")}
                </p>
              )}
            </div>

            <nav className="docs-nav" aria-label={t("nav.pagesLabel")}>
              {groupedDocs.length === 0 ? (
                <p className="muted">{t("search.noMatches", { query })}</p>
              ) : (
                groupedDocs.map(([section, entries]) => (
                  <div className="docs-nav-group" key={section}>
                    <span className="docs-nav-section">{sectionLabel(t, section)}</span>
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

          <article className="card docs-content" aria-label={t("content.label")}>
            {docLoading && !doc && (
              <div className="loading-row">
                <div className="spinner" aria-hidden="true" />
                <span>{t("content.loading")}</span>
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
                  {t("actions.retry")}
                </button>
              </div>
            )}
            {!selectedSlug && (
              <p className="muted">{t("content.selectPrompt")}</p>
            )}
            {doc && (
              <>
                <div className="docs-doc-title">
                  <p className="eyebrow">{t("content.eyebrow")}</p>
                  <h2>{doc.title || selectedSlug}</h2>
                </div>

                {fallbackNotice && (
                  <div className="banner banner-warn docs-fallback-notice" role="status">
                    {t("fallbackNotice.before", { language: fallbackLanguage })}{" "}
                    <Link to="/translate">{t("fallbackNotice.link")}</Link>
                    {t("fallbackNotice.after")}
                  </div>
                )}

                {showDisclaimer && (
                  <div className="banner banner-warn ai-disclaimer" role="note">
                    <strong>{t("aiDisclaimer.label")}</strong> {t("aiDisclaimer.body")}
                  </div>
                )}

                {toc.length > 0 && (
                  <nav className="docs-toc" aria-label={t("toc.label")}>
                    <h3>{t("toc.title")}</h3>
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
                    components={markdownComponents}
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
