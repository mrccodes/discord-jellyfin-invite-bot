import "i18next";

import type advanced from "./locales/en/advanced.json";
import type common from "./locales/en/common.json";
import type dashboard from "./locales/en/dashboard.json";
import type docs from "./locales/en/docs.json";
import type settings from "./locales/en/settings.json";
import type setup from "./locales/en/setup.json";
import type users from "./locales/en/users.json";
import type webhooks from "./locales/en/webhooks.json";

type EnglishResources = {
  common: typeof common;
  setup: typeof setup;
  settings: typeof settings;
  dashboard: typeof dashboard;
  advanced: typeof advanced;
  users: typeof users;
  webhooks: typeof webhooks;
  docs: typeof docs;
};

declare module "i18next" {
  interface CustomTypeOptions {
    defaultNS: "common";
    keySeparator: ".";
    nsSeparator: ":";
    returnNull: false;
    resources: EnglishResources;
  }
}
