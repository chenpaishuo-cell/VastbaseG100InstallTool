/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./templates/**/*.html",
    "./static/**/*.js"
  ],
  theme: {
    extend: {
      colors: {
        brand: "#1e6f5c",
        brandStrong: "#155444",
        ink: "#18202a",
        muted: "#647184",
        line: "#dce2ea",
        page: "#f6f7f9"
      },
      boxShadow: {
        panel: "0 10px 28px rgba(24, 32, 42, .08)"
      }
    }
  },
  safelist: [
    "dot",
    "success",
    "failed",
    "hidden"
  ],
  plugins: []
};
