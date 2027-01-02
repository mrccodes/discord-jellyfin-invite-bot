import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { DocIndexEntry } from "../api/types";
import { useToast } from "../components/ToastProvider";
import { getActiveLocale, getSupportedLocales, type SupportedLocale } from "../i18n";
import { errorToMessage } from "../utils/format";

const MARKDOWN_COMPONENTS: Components = {
  a: ({ href, children }) => (
    <a
      href={href}
      target={href && /^https?:/.test(href) ? "_blank" : undefined}
      rel="noreferrer"
    >
      {children}
    </a>
  ),
};

export default function TranslatePage() {
  const { t } = useTranslation("docs");
  const activeLocale = getActiveLocale();
  const { pushToast } = useToast();
  const [docsIndex, setDocsIndex] = useState<DocIndexEntry[] | null>(null);
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [usedFallback, setUsedFallback] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setMarkdown(null);
    setUsedFallback(false);
    const load = async () => {
      let index: DocIndexEntry[] | null = null;
      try {
        index = await api.listDocs();
      } catch {
        index = null;
      }
      if (!active) return;
      setDocsIndex(index);
      let slug = "translations";
      if (index && activeLocale !== "en") {
        const localized = index.find(
          (entry) =>
            (entry.base || entry.slug) === "translations" &&
            (entry.lang || "en") === activeLocale,
        );
        if (localized) slug = localized.slug;
      }
      setUsedFallback(activeLocale !== "en" && slug === "translations");
      try {
        const doc = await api.getDoc(slug);
        if (active) setMarkdown(doc.markdown);
      } catch (caught) {
        if (active) pushToast(errorToMessage(caught), "error");
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, [activeLocale, pushToast]);

  const supportedLocales = getSupportedLocales();
  const languageName = useMemo(() => {
    const meta = supportedLocales.find((locale) => locale.code === activeLocale);
    return meta?.nativeName || activeLocale;
  }, [activeLocale, supportedLocales]);

  const docCoverage = useMemo(() => {
    if (!docsIndex) return null;
    const bases = new Map<string, Set<string>>();
    for (const entry of docsIndex) {
      const base = entry.base || entry.slug;
      const lang = entry.lang || "en";
      const langs = bases.get(base);
      if (langs) langs.add(lang);
      else bases.set(base, new Set([lang]));
    }
    return bases;
  }, [docsIndex]);

  const totalDocs = docCoverage ? docCoverage.size : 0;
  const localeStatus = (locale: SupportedLocale): string => {
    if (!docCoverage) return t("translate.languages.docsUnknown");
    if (locale.code === "en") {
      return t("translate.languages.sourceDocs", { total: totalDocs });
    }
    let translated = 0;
    for (const langs of docCoverage.values()) {
      if (langs.has(locale.code)) translated += 1;
    }
    if (translated === 0) {
      return t("translate.languages.docsFallback", { total: totalDocs });
    }
    return t("translate.languages.docsCoverage", { translated, total: totalDocs });
  };

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>{t("translate.title")}</h1>
          <p className="muted">{t("translate.description")}</p>
        </div>
        <Link className="btn btn-secondary" to="/docs">
          {t("translate.allDocs")}
        </Link>
      </header>

      <div className="info-card">
        <h3>{t("translate.languages.title")}</h3>
        <p className="muted">{t("translate.languages.canonicalTagNote")}</p>
        <table className="table">
          <thead>
            <tr>
              <th>{t("translate.languages.columns.language")}</th>
              <th>{t("translate.languages.columns.status")}</th>
            </tr>
          </thead>
          <tbody>
            {supportedLocales.map((locale) => (
              <tr key={locale.code}>
                <td>
                  <span lang={locale.code}>{locale.nativeName}</span>
                  <span className="muted">
                    {" "}
                    {locale.code} · {locale.dir}
                    {locale.englishName && locale.englishName !== locale.nativeName
                      ? ` · ${locale.englishName}`
                      : ""}
                  </span>
                </td>
                <td>{localeStatus(locale)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="info-card">
        <h3>{t("translate.catalogMap.title")}</h3>
        <ul>
          <li>{t("translate.catalogMap.webUi")}</li>
          <li>{t("translate.catalogMap.setupWizard")}</li>
          <li>{t("translate.catalogMap.settingsAdmin")}</li>
          <li>{t("translate.catalogMap.inAppDocs")}</li>
          <li>{t("translate.catalogMap.discordBot")}</li>
          <li>{t("translate.catalogMap.slashCommands")}</li>
          <li>{t("translate.catalogMap.notificationsErrorsHelp")}</li>
        </ul>
        <p className="muted">{t("translate.catalogMap.identifiers")}</p>
      </div>

      <div className="info-card">
        <h3>{t("translate.localeSettings.title")}</h3>
        <p className="muted">{t("translate.localeSettings.description")}</p>
      </div>

      <div className="info-card">
        <h3>{t("translate.docsRules.title")}</h3>
        <p className="muted">{t("translate.docsRules.description")}</p>
      </div>

      <div className="info-card">
        <h3>{t("translate.workflow.title")}</h3>
        <p>{t("translate.workflow.review")}</p>
        <ol>
          <li>{t("translate.workflow.issue")}</li>
          <li>{t("translate.workflow.copy")}</li>
          <li>{t("translate.workflow.check")}</li>
          <li>{t("translate.workflow.accept")}</li>
          <li>{t("translate.workflow.pr")}</li>
        </ol>
      </div>

      {usedFallback && (
        <div className="banner banner-warn" role="status">
          {t("translate.fallbackNotice", { language: languageName })}
        </div>
      )}

      {loading ? (
        <p className="muted">{t("translate.loading")}</p>
      ) : markdown ? (
        <div className="info-card markdown-body">
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
            {markdown}
          </ReactMarkdown>
        </div>
      ) : null}
    </div>
  );
}
