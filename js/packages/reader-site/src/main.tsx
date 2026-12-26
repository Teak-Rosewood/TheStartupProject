import { createApiClient } from "@tsp/api-client";
import { ReaderApi } from "@tsp/reader";
import "@tsp/reader/styles.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import "./site.css";

// VITE_PUBLISHER_ORG_ID is the organization whose stories this site shows (the engage routes' namespace).
const orgId = import.meta.env.VITE_PUBLISHER_ORG_ID ?? "";
const api = new ReaderApi(createApiClient(), orgId);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <App api={api} title={import.meta.env.VITE_SITE_TITLE ?? "Stories"} />
    </BrowserRouter>
  </StrictMode>,
);
