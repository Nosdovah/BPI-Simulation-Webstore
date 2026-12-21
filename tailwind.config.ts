import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        ink: "#181818",
        charcoal: "#181818",
        smoke: "#4D4E4F",
        muted: "#A0A0A0",
        bone: "#F7F7F7",
        mist: "#F2F2F2",
        line: "#E9E9E9",
        brass: "#B08D57",
        alert: "#E43131",
        success: "#3DAB25",
      },
      fontFamily: {
        display: ["Kumbh Sans", "Helvetica Neue", "Arial", "sans-serif"],
        sans: ["Kumbh Sans", "Helvetica Neue", "Arial", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      letterSpacing: {
        widest2: "0.1em",
      },
      boxShadow: {
        header: "0 4px 15px rgba(0, 0, 0, 0.05)",
      },
    },
  },
  plugins: [],
};

export default config;
