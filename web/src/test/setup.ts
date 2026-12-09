import * as matchers from "@testing-library/jest-dom/matchers";

// Extend the global expect directly (the package's own vitest entry can load a second vitest copy through the .nosync symlink).
expect.extend(matchers);
