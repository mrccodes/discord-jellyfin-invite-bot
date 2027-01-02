import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { getActiveLocale, getSupportedLocales, setActiveLocale } from "../i18n";

export function LanguageSelector() {
  // Subscribe to language changes so the select value stays in sync without reloading.
  const { t } = useTranslation("common");
  const selectId = useId();
  const [announcement, setAnnouncement] = useState("");
  const supportedLocales = getSupportedLocales();
  const activeLocale = getActiveLocale();

  if (supportedLocales.length <= 1) {
    return null;
  }

  const handleChange = (code: string) => {
    const selected = setActiveLocale(code);
    const locale = supportedLocales.find((item) => item.code === selected);
    const nativeName = locale?.nativeName ?? selected;
    setAnnouncement(t("languageSelector.changed", { language: nativeName }));
  };

  return (
    <span className="language-selector">
      <label className="sr-only" htmlFor={selectId}>
        {t("languageSelector.label")}
      </label>
      <select
        id={selectId}
        className="input language-select"
        value={activeLocale}
        onChange={(event) => handleChange(event.target.value)}
      >
        {supportedLocales.map((locale) => (
          <option key={locale.code} value={locale.code} lang={locale.code}>
            {locale.nativeName}
          </option>
        ))}
      </select>
      <span className="sr-only" role="status" aria-live="polite">
        {announcement}
      </span>
    </span>
  );
}

export default LanguageSelector;
