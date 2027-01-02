import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

import { setCsrfToken } from "../api/client";
import { resetI18n } from "../i18n";

const initialDocumentTitle = typeof document !== "undefined" ? document.title : "";

if (typeof window !== "undefined" && !window.matchMedia) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
}

beforeEach(() => {
  try {
    window.localStorage.removeItem("usherr-locale");
  } catch {
    // Storage may be unavailable in some environments.
  }
  resetI18n();
  if (typeof document !== "undefined") {
    document.documentElement.lang = "en";
    document.documentElement.dir = "ltr";
    document.title = initialDocumentTitle;
  }
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  setCsrfToken("");
});
