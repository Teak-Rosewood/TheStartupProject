/** A link to the hosted status page set as `statusUrl` in config.json; nothing when it is not set. */
export function StatusLink({ url, children = "Status" }: { url?: string; children?: string }) {
  if (!url) return null;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}
