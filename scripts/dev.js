#!/usr/bin/env node
/**
 * npm run dev — start Aurelia Streamlit app
 */
const { runPython, resolvePython, root } = require("./run-python");
const path = require("path");

const python = resolvePython();
console.log(`Aurelia BI Agent`);
console.log(`Python: ${python}`);
console.log(`App:    ${path.join(root, "app.py")}`);
console.log(`Open:   http://localhost:8501`);
console.log("");

runPython(["-m", "streamlit", "run", "app.py", "--server.headless", "true"]);
