import "@fontsource-variable/inter";
import "@fontsource-variable/space-grotesk";
import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import { AgentProvider } from "./agent";
import { AuthProvider } from "./auth";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode><AuthProvider><BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><AgentProvider><App /></AgentProvider></BrowserRouter></AuthProvider></React.StrictMode>,
);
