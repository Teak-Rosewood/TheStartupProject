import { useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
import { unwrap, type ApiClient } from "@tsp/api-client";
import { useSession } from "./session";
import { useI18n } from "./i18n";

export const KINDS = ["bug", "idea", "praise", "other"] as const;

export const MAX_MESSAGE = 2000;

export function sendFeedback(client: ApiClient, kind: string, message: string, path: string) {
  return unwrap(client.POST("/api/feedback", { body: { kind, message, path } }));
}

/** A small form in the header: a bug, an idea or a kind word, sent with the page it came from. */
export function Feedback() {
  const { client } = useSession();
  const { pathname } = useLocation();
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<string>("idea");
  const [message, setMessage] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  if (!open) {
    return (
      <button
        onClick={() => {
          setOpen(true);
          setState("idle");
        }}
      >
        {t("feedback.button")}
      </button>
    );
  }
  if (state === "sent") {
    return (
      <span role="status">
        {t("feedback.thanks")} <button onClick={() => setOpen(false)}>{t("common.close")}</button>
      </span>
    );
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    setState("sending");
    setError(null);
    try {
      await sendFeedback(client, kind, message, pathname);
      setMessage("");
      setState("sent");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setState("idle");
    }
  }
  return (
    <form onSubmit={submit} aria-label={t("feedback.form")}>
      <label>
        {t("feedback.about")}{" "}
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`feedbackKind.${k}`)}
            </option>
          ))}
        </select>
      </label>
      <label>
        {t("feedback.message")}
        <textarea
          value={message}
          maxLength={MAX_MESSAGE}
          rows={4}
          required
          onChange={(e) => setMessage(e.target.value)}
        />
      </label>
      <p>{t("feedback.privacy")}</p>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={state === "sending" || !message.trim()}>
        {state === "sending" ? t("feedback.sending") : t("feedback.send")}
      </button>{" "}
      <button type="button" onClick={() => setOpen(false)}>
        {t("common.cancel")}
      </button>
    </form>
  );
}
