// Load Monaco from the app bundle instead of a CDN, so the editor works
// offline and no student code or page traffic reaches a third party.
//
// Only the editor core (find, folding, multi-cursor, ...) and the syntax
// highlighters for the languages the workspace maps are bundled. The full
// `monaco-editor` entry also bundles the TypeScript/CSS/HTML/JSON language
// services, which multiply the bundle size and which students do not need.
import * as monaco from "monaco-editor/esm/vs/editor/edcore.main";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution";
import "monaco-editor/esm/vs/basic-languages/java/java.contribution";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution";
import "monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution";
import "monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution";
import "monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution";
import "monaco-editor/esm/vs/basic-languages/go/go.contribution";
import "monaco-editor/esm/vs/basic-languages/rust/rust.contribution";
import "monaco-editor/esm/vs/basic-languages/xml/xml.contribution";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution";
import { loader } from "@monaco-editor/react";

if (typeof window !== "undefined" && !window.MonacoEnvironment) {
  window.MonacoEnvironment = {
    // The core editor worker (diffing, word ranges). The basic languages above
    // tokenize on the main thread and need no worker of their own.
    getWorker() {
      return new Worker(new URL("monaco-editor/esm/vs/editor/editor.worker.js", import.meta.url));
    },
  };
}

loader.config({ monaco });

export default monaco;
