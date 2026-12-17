import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type Notice = Schemas["NotificationOut"];

export const notificationsApi = (client: ApiClient) => ({
  list: (limit = 20) => unwrap(client.GET("/api/me/notifications", { params: { query: { limit } } })),
  markAllRead: () => unwrap(client.POST("/api/me/notifications/read", { body: {} })),
});

/** A link inside the web app opens in place; an https link opens normally; anything else is not a link. */
export function noticeLink(url: string | null): { inApp: string } | { href: string } | null {
  if (!url) return null;
  if (url === "/app" || url.startsWith("/app/")) return { inApp: url.slice(4) || "/" };
  if (url.startsWith("https://")) return { href: url };
  return null;
}

function When({ at }: { at: string }) {
  const d = new Date(at);
  return <time dateTime={at}>{Number.isNaN(d.getTime()) ? at : d.toLocaleString()}</time>;
}

/** The header's Notifications button: unread count, the latest notices, and "Mark all as read". */
export function Notifications() {
  const { client } = useSession();
  const [data, setData] = useState<Schemas["NotificationsOut"] | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(() => {
    notificationsApi(client)
      .list()
      .then(setData, () => setData(null));
  }, [client]);
  useEffect(load, [load]);

  if (!data) return null;
  const label = data.unread ? `Notifications (${data.unread})` : "Notifications";

  const toggle = () => {
    if (!open) load();
    setOpen(!open);
  };
  const markAll = async () => {
    setErr(null);
    try {
      await notificationsApi(client).markAllRead();
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <>
      <button onClick={toggle} aria-expanded={open}>
        {label}
      </button>
      {open && (
        <section aria-label="Notifications">
          {err && <p role="alert">{err}</p>}
          {data.items.length === 0 ? (
            <p>Nothing yet.</p>
          ) : (
            <ul>
              {data.items.map((n) => {
                const link = noticeLink(n.url);
                const title = n.read ? n.title : <b>{n.title}</b>;
                return (
                  <li key={n.id}>
                    {link && "inApp" in link ? (
                      <Link to={link.inApp} onClick={() => setOpen(false)}>
                        {title}
                      </Link>
                    ) : link ? (
                      <a href={link.href} target="_blank" rel="noopener noreferrer">
                        {title}
                      </a>
                    ) : (
                      title
                    )}{" "}
                    <small>
                      <When at={n.created_at} />
                    </small>
                    <p>{n.body}</p>
                  </li>
                );
              })}
            </ul>
          )}
          {data.unread > 0 && <button onClick={markAll}>Mark all as read</button>}
        </section>
      )}
    </>
  );
}
