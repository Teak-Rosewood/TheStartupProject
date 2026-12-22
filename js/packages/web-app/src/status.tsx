import { useI18n } from "./i18n";

/** A link to the hosted status page set as `statusUrl` in config.json; nothing when it is not set. */
export function StatusLink({ url, children }: { url?: string; children?: string }) {
  const { t } = useI18n();
  if (!url) return null;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer">
      {children ?? t("app.status")}
    </a>
  );
}
