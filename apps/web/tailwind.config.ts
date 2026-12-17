import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        brand: {
          50: "#eef7f3",
          100: "#d6ece2",
          500: "#0f766e",
          600: "#0d5f59",
          700: "#114e49",
        },
      },
    },
  },
  plugins: [],
};

export default config;
