import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import { Dashboard } from "./Dashboard";
import "./styles.css";

// index.html provides the one element that React manages.
const root = document.getElementById("root");
if (!root) throw new Error("Missing dashboard root");
createRoot(root).render(<Dashboard />);
