import { describe, expect, it } from "vitest";

import { buildTree, countDirs, filePaths, type TreeDir, type TreeNode } from "./tree";

const names = <T>(dir: TreeDir<T>) => dir.children.map((c: TreeNode<T>) => c.name);

describe("buildTree", () => {
  const paths = [
    "Math/Algebra/Linear.pdf",
    "Lecture10.pdf",
    "Math/Calculus.pdf",
    "Lecture2.pdf",
    "Art/b.pdf",
  ];
  const tree = buildTree(paths, (p) => p);

  it("puts folders first and sorts names naturally", () => {
    expect(names(tree)).toEqual(["Art", "Math", "Lecture2.pdf", "Lecture10.pdf"]);
  });

  it("counts files recursively", () => {
    expect(tree.fileCount).toBe(5);
    const math = tree.children[1] as TreeDir<string>;
    expect(math.fileCount).toBe(2);
    expect(names(math)).toEqual(["Algebra", "Calculus.pdf"]);
    expect(countDirs(tree)).toBe(3);
  });

  it("keeps full relative paths and items", () => {
    const math = tree.children[1] as TreeDir<string>;
    const linear = (math.children[0] as TreeDir<string>).children[0];
    expect(linear).toMatchObject({
      kind: "file",
      path: "Math/Algebra/Linear.pdf",
      item: "Math/Algebra/Linear.pdf",
    });
  });

  it("lists file paths under a folder", () => {
    expect(filePaths(tree.children[1] as TreeDir<string>)).toEqual([
      "Math/Algebra/Linear.pdf",
      "Math/Calculus.pdf",
    ]);
    expect(filePaths(tree)).toHaveLength(5);
  });

  it("handles an empty list", () => {
    expect(buildTree([], (p: string) => p)).toMatchObject({ children: [], fileCount: 0 });
  });
});
