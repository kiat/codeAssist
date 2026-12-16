import {
  ensureRequiredFiles,
  filesFromDraft,
  languageForPath,
  normalizePath,
  sameFiles,
  starterFiles,
  validateNewPath,
} from "../../../../components/workspace/workspaceUtils";

test("normalizePath accepts what the backend accepts", () => {
  expect(normalizePath("src\\Main.java")).toBe("src/Main.java");
  expect(normalizePath("./a.py")).toBe("a.py");
  expect(normalizePath("pkg/__init__.py")).toBe("pkg/__init__.py");
  for (const bad of ["", "/abs.py", "../x.py", "my file.py", ".env", "-x.py", "a;b.py"]) {
    expect(() => normalizePath(bad)).toThrow();
  }
});

test("validateNewPath needs an extension and a free name", () => {
  const files = [{ path: "pkg/a.py" }, { path: "main.py" }];
  expect(validateNewPath("b.py", files)).toBeNull();
  expect(validateNewPath("Makefile", files)).toMatch(/extension/);
  expect(validateNewPath("MAIN.py", files)).toMatch(/already exists/);
  expect(validateNewPath("pkg", files)).toMatch(/extension/);
  expect(validateNewPath("pkg.py/x.py", [{ path: "pkg.py" }])).toMatch(/clashes/);
  expect(validateNewPath("main.py", files, "main.py")).toBeNull();
});

test("languageForPath", () => {
  expect(languageForPath("a.py")).toBe("python");
  expect(languageForPath("src/Main.java")).toBe("java");
  expect(languageForPath("notes")).toBe("plaintext");
});

test("ensureRequiredFiles adds missing required names at the top level", () => {
  // A copy in a folder doesn't count: the autograder looks at the top level.
  const files = [{ path: "src/Fraction.java", content: "x" }, { path: "Main.java", content: "y" }];
  expect(ensureRequiredFiles(files, ["Fraction.java", "Main.java"])).toEqual([
    { path: "src/Fraction.java", content: "x" },
    { path: "Main.java", content: "y" },
    { path: "Fraction.java", content: "" },
  ]);
  expect(ensureRequiredFiles(files, [])).toBe(files);
});

test("filesFromDraft handles new and old drafts", () => {
  expect(filesFromDraft(null)).toBeNull();
  expect(filesFromDraft({ files: [{ path: "a.py", content: null }] })).toEqual([{ path: "a.py", content: "" }]);
  expect(filesFromDraft({ content: "x", file_name: "old.py" })).toEqual([{ path: "old.py", content: "x" }]);
  expect(filesFromDraft({ content: "x", file_name: "old.py" }, ["calc.py"])).toEqual([{ path: "calc.py", content: "x" }]);
});

test("starterFiles prefers starter files, then required names, then the default", () => {
  expect(starterFiles({ starter_files: [{ path: "m.py", content: "#" }] }, "d.py")).toEqual([{ path: "m.py", content: "#" }]);
  expect(starterFiles({ submission_files: ["a.py"] }, "d.py")).toEqual([{ path: "a.py", content: "" }]);
  expect(starterFiles({}, "d.py")).toEqual([{ path: "d.py", content: "" }]);
});

test("sameFiles ignores order", () => {
  const a = [{ path: "a", content: "1" }, { path: "b", content: "2" }];
  expect(sameFiles(a, [a[1], a[0]])).toBe(true);
  expect(sameFiles(a, [a[0]])).toBe(false);
  expect(sameFiles(a, null)).toBe(false);
});
