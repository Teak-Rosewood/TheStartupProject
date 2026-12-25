import { useState, type FormEvent } from "react";
import type { CmsApi, ItemDetail } from "./cms";
import { useI18n } from "./i18n";
import { message } from "./stories";

/** A story's topics, as a comma separated line saved on its own: topics are not versioned. */
export function Topics({ cms, item, onChange }: { cms: CmsApi; item: ItemDetail; onChange: () => void }) {
  const { t } = useI18n();
  const [text, setText] = useState((item.topics ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const names = text.split(",").map((x) => x.trim()).filter(Boolean);
      const out = await cms.setTopics(item.id, names);
      setText(out.topics.join(", "));
      setSaved(true);
      onChange();
    } catch (x) {
      setErr(message(x));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="editor">
      <label>
        {t("topics.label")}{" "}
        <input
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setSaved(false);
          }}
          aria-describedby="topics-help"
        />
      </label>
      <small id="topics-help">{t("topics.help")}</small>
      {err && <p role="alert">{err}</p>}
      {saved && <p role="status">{t("topics.saved")}</p>}
      <p className="buttons">
        <button disabled={busy}>{t("topics.save")}</button>
      </p>
    </form>
  );
}
