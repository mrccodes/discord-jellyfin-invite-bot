import { useEffect, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import { useToast } from "../components/ToastProvider";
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
  const { pushToast } = useToast();
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    api
      .getDoc("translations")
      .then((doc) => {
        if (active) setMarkdown(doc.markdown);
      })
      .catch((caught) => {
        if (active) pushToast(errorToMessage(caught), "error");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [pushToast]);

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <h1>Translate usherr</h1>
          <p className="muted">Help more people set up usherr in their own language.</p>
        </div>
        <Link className="btn btn-secondary" to="/docs">
          All docs
        </Link>
      </header>

      <div className="info-card">
        <h3>Languages</h3>
        <table className="table">
          <thead>
            <tr>
              <th>Language</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>English</td>
              <td>Shipped — in-app docs, wizard, and UI</td>
            </tr>
            <tr>
              <td>Your language</td>
              <td>Welcome — human translations preferred</td>
            </tr>
          </tbody>
        </table>
      </div>

      {loading ? (
        <p className="muted">Loading translation guide…</p>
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
