import requests
import os
from scanner import scan_project
import pypdf
# Create output folder
os.makedirs("generated_docs", exist_ok=True)

# Chunk function
def chunk_code(code, size=500):
    chunks = []
    for i in range(0, len(code), size):
        chunks.append(code[i:i+size])
    return chunks

# Get files
files = scan_project(".")

#  Loop over files
for file in files:
    print(f"\nProcessing file: {file}")

    # Read file
    with open(file, "r") as f:
        code = f.read()

    chunks = chunk_code(code)

    full_explanation = ""   #  inside file loop

    #  Loop over chunks
    for chunk in chunks:
        prompt = f"""
You are a senior software engineer.

Explain this part of the code:

{chunk}
"""

        response = requests.post(
            "http://localhost:11434/api/generate",
            json={
                "model": "llama3",
                "prompt": prompt,
                "stream": False
            },
            timeout=60
        )

        result = response.json()
        full_explanation += result["response"] + "\n\n"

    #  Save AFTER chunk loop (once per file)
    file_name = file.split("/")[-1] + ".md"

    with open(f"generated_docs/{file_name}", "w") as f:
        f.write("# Documentation\n\n")
        f.write(full_explanation)

    print(f"Saved: {file_name}")