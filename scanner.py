import os
import pypdf
def scan_project(path):
    files = []

    # Walk through folder
    for root, dirs, filenames in os.walk(path):
        for file in filenames:
            # Only take Python files
            if file.endswith((".py",".js",".java",".cpp",".c")):
                full_path = os.path.join(root, file)
                files.append(full_path)

    return files