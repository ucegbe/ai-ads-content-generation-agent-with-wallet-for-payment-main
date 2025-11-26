#!/bin/bash

# Get region from environment variable or default to us-east-1
AWS_REGION=${AWS_REGION:-us-east-1}

# Check if secret name is provided as an argument
if [ $# -eq 0 ]; then
    echo "Error: Secret name must be provided as an argument."
    echo "Usage: $0 <secret-name>"
    exit 1
fi

SECRET_NAME=$1

# Read the .env file and create a JSON string
# Strip both single and double quotes
SECRET_STRING=$(sed -E 's/^([^=]+)=["'\''"]?(.*)["'\''"]?$/"\1":"\2"/' .env | \
    sed -E 's/"(.*)["\'\''"]"$/"\1"/' | \
    sed ':a;N;$!ba;s/\n/,/g' | \
    sed 's/^/{/; s/$/}/')

# Update the existing secret in Secrets Manager
aws secretsmanager update-secret \
    --secret-id $SECRET_NAME \
    --secret-string "$SECRET_STRING" \
    --region $AWS_REGION

if [ $? -eq 0 ]; then
    echo "Secret '$SECRET_NAME' has been successfully updated in AWS Secrets Manager in region $AWS_REGION."
else
    echo "Error: Failed to update secret '$SECRET_NAME' in AWS Secrets Manager."
    exit 1
fi