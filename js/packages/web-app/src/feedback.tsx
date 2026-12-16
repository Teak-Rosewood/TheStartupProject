import { useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
import { unwrap, type ApiClient } from "@tsp/api-client";
import { useSession } from "./session";

export const KINDS = [
  { value: "bug", label: "Something is broken" },
  { value: "idea", label: "An idea" },
  { value: "praise", label: "Something I like" },
  { value: "other", label: "Something else" },
] as const;

export const MAX_MESSAGE = 2000;

export function sendFeedback(client: ApiClient, kind: string, message: string, path: string) {
  return unwrap(client.POST("/api/feedback", { body: { kind, message, path } }));
}

/** A small form in the header: a bug, an idea or a kind word, sent with the page it came from. */
export function Feedback() {
  const { client } = useSession();
  const { pathname } = useLocation();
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
        Feedback
      </button>
    );
  }
  if (state === "sent") {
    return (
      <span role="status">
        Thanks, we read every message. <button onClick={() => setOpen(false)}>Close</button>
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
    <form onSubmit={submit} aria-label="Send feedback">
      <label>
        What is it about?{" "}
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {KINDS.map((k) => (
            <option key={k.value} value={k.value}>
              {k.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Message
        <textarea
          value={message}
          maxLength={MAX_MESSAGE}
          rows={4}
          required
          onChange={(e) => setMessage(e.target.value)}
        />
      </label>
      <p>We see your email address and this page's address with it, so we can reply.</p>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={state === "sending" || !message.trim()}>
        {state === "sending" ? "Sending…" : "Send"}
      </button>{" "}
      <button type="button" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </form>
  );
}
