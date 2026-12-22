import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { createAuth } from "./auth";
import { loadConfig } from "./config";
import { createI18n, loadLanguage, pickLang } from "./i18n";
import "./styles.css";

const root = createRoot(document.getElementById("root")!);
loadConfig().then(
  (cfg) => root.render(<StrictMode><App cfg={cfg} auth={createAuth(cfg)} /></StrictMode>),
  (e) => {
    const lang = pickLang(null);
    void loadLanguage(lang).finally(() =>
      root.render(<p role="alert">{createI18n(lang).t("app.notConfigured", { error: String(e.message) })}</p>),
    );
  },
);
