import { Link } from "react-router-dom";

import { ChangePasswordCard } from "../components/ChangePasswordCard";

export default function AccountPage() {
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Account</p>
          <h1>My account</h1>
          <p className="muted">
            Change your own Web UI password. Changing it keeps this session signed in and signs
            out your other sessions.
          </p>
        </div>
      </div>

      <div className="grid grid-two">
        <ChangePasswordCard />

        <section className="card info-card" aria-labelledby="account-access-heading">
          <h2 id="account-access-heading">Access and sessions</h2>
          <p className="muted">
            Sessions use a 30-day sliding cookie with no idle timeout. Use{" "}
            <strong>Sign out</strong> in the sidebar to revoke this session immediately.
          </p>
          <p className="help-text">
            Administrators manage other accounts on <Link to="/users">Users</Link>. See{" "}
            <Link to="/docs/authentication">Authentication &amp; users</Link> for details.
          </p>
        </section>
      </div>
    </div>
  );
}
