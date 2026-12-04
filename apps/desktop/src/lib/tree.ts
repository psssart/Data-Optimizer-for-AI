export interface TreeFile<T> {
  kind: "file";
  name: string;
  path: string;
  item: T;
}

export interface TreeDir<T> {
  kind: "dir";
  name: string;
  path: string;
  children: TreeNode<T>[];
  fileCount: number;
}

export type TreeNode<T> = TreeFile<T> | TreeDir<T>;

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Build a sorted directory tree (folders first) from items with POSIX relative paths. */
export function buildTree<T>(items: readonly T[], pathOf: (item: T) => string): TreeDir<T> {
  const root: TreeDir<T> = { kind: "dir", name: "", path: "", children: [], fileCount: 0 };
  for (const item of items) {
    const parts = pathOf(item).split("/").filter(Boolean);
    const fileName = parts.pop();
    if (fileName === undefined) continue;
    let dir = root;
    dir.fileCount += 1;
    for (const part of parts) {
      let next = dir.children.find(
        (child): child is TreeDir<T> => child.kind === "dir" && child.name === part,
      );
      if (!next) {
        const path = dir.path ? `${dir.path}/${part}` : part;
        next = { kind: "dir", name: part, path, children: [], fileCount: 0 };
        dir.children.push(next);
      }
      next.fileCount += 1;
      dir = next;
    }
    const path = dir.path ? `${dir.path}/${fileName}` : fileName;
    dir.children.push({ kind: "file", name: fileName, path, item });
  }
  sortTree(root);
  return root;
}

function sortTree<T>(dir: TreeDir<T>): void {
  dir.children.sort((a, b) =>
    a.kind === b.kind ? collator.compare(a.name, b.name) : a.kind === "dir" ? -1 : 1,
  );
  for (const child of dir.children) if (child.kind === "dir") sortTree(child);
}

export function countDirs<T>(dir: TreeDir<T>): number {
  return dir.children.reduce(
    (total, child) => (child.kind === "dir" ? total + 1 + countDirs(child) : total),
    0,
  );
}

/** Paths of every file under `dir`, in tree order. */
export function filePaths<T>(dir: TreeDir<T>): string[] {
  return dir.children.flatMap((child) => (child.kind === "file" ? [child.path] : filePaths(child)));
}
