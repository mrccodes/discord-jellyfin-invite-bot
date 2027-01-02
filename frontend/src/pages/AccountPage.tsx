import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { ChangePasswordCard } from "../components/ChangePasswordCard";

export default function AccountPage() {
  const { t } = useTranslation("common");

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("account.eyebrow")}</p>
          <h1>{t("account.title")}</h1>
          <p className="muted">{t("account.description")}</p>
        </div>
      </div>

      <div className="grid grid-two">
        <ChangePasswordCard />

        <section className="card info-card" aria-labelledby="account-access-heading">
          <h2 id="account-access-heading">{t("account.sessionsTitle")}</h2>
          <p className="muted">
            {t("account.sessionsBodyBefore")} <strong>{t("actions.signOut")}</strong>{" "}
            {t("account.sessionsBodyAfter")}
          </p>
          <p className="help-text">
            {t("account.docsBodyPrefix")} <Link to="/users">{t("nav.users")}</Link>
            {t("account.docsBodyBetween")}{" "}
            <Link to="/docs/authentication">{t("account.authenticationDocs")}</Link>{" "}
            {t("account.docsBodyAfter")}
          </p>
        </section>
      </div>
    </div>
  );
}
