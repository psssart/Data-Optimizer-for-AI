import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";
import { BackendProvider } from "./backend/BackendContext";
import { JobsProvider } from "./jobs/JobsContext";
import { ThemeProvider } from "./theme/ThemeContext";
import { applyTheme, mediaTheme, readPreference, resolveTheme } from "./theme/theme";
import "./index.css";

// Before the first paint, so the app does not flash the other theme.
applyTheme(resolveTheme(readPreference(), mediaTheme()));

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <ThemeProvider>
      <BackendProvider>
        <JobsProvider>
          <App />
        </JobsProvider>
      </BackendProvider>
    </ThemeProvider>
  </React.StrictMode>,
);
