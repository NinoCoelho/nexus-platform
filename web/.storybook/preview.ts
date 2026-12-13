import type { Preview } from "@storybook/react";
import "@fontsource-variable/inter";
import "../src/styles/tokens.css";
import "../src/styles/base.css";
import "../src/styles/components.css";

const preview: Preview = {
  parameters: {
    layout: "padded",
  },
  globalTypes: {
    theme: {
      description: "tema light/dark",
      toolbar: {
        title: "tema",
        items: [
          { value: "light", title: "claro" },
          { value: "dark", title: "escuro" },
        ],
        dynamicTitle: true,
      },
    },
  },
  decorators: [
    (Story, context) => {
      document.documentElement.dataset.theme = context.globals.theme ?? "light";
      return Story();
    },
  ],
};

export default preview;
