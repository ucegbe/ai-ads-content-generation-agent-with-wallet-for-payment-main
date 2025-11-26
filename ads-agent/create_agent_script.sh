#!/bin/bash

# Function to check if a command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Check if pip is installed
if ! command_exists pip; then
    echo "pip is not installed. Please install pip first."
    exit 1
fi

# Install boto3 if not already installed
if ! python3 -c "import boto3" &> /dev/null; then
    echo "Installing boto3..."
    pip install boto3
    pip install -r requirements.txt
else
    echo "boto3 is already installed."
fi

# Check if the Python script exists
PYTHON_SCRIPT="create_agentcore_runtime.py"
if [ ! -f "$PYTHON_SCRIPT" ]; then
    echo "Error: Python script '$PYTHON_SCRIPT' not found."
    exit 1
fi


# Execute the Python script with all provided arguments
python3 "$PYTHON_SCRIPT" "$@"