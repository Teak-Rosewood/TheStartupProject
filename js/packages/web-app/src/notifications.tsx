import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useI18n } from "./i18n";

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
  const { dateTime } = useI18n();
  return <time dateTime={at}>{Number.isNaN(new Date(at).getTime()) ? at : dateTime(at)}</time>;
}

/** The header's Notifications button: unread count, the latest notices, and "Mark all as read". */
export function Notifications() {
  const { client } = useSession();
  const { t } = useI18n();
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
  const label = data.unread ? t("notifications.unread", { unread: data.unread }) : t("notifications.title");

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
        <section aria-label={t("notifications.title")}>
          {err && <p role="alert">{err}</p>}
          {data.items.length === 0 ? (
            <p>{t("notifications.none")}</p>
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
          {data.unread > 0 && <button onClick={markAll}>{t("notifications.markAll")}</button>}
        </section>
      )}
    </>
  );
}
