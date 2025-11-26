#!/bin/bash

# ============================================================================
# Deploy to Amazon ECR Script
# ============================================================================
#
# This script builds, tags, and pushes the Docker image to Amazon ECR
#
# Prerequisites:
#   - AWS CLI configured with appropriate credentials
#   - Docker installed and running
#   - Permissions to create/push to ECR repositories
#
# Usage: ./deploy_to_ecr.sh [repository-name] [region]
#
# ============================================================================

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# ============================================================================
# Configuration
# ============================================================================
ECR_REPOSITORY=${ECR_REPOSITORY_NAME}
AWS_REGION=${AWS_REGION:-${2:-us-east-1}}
IMAGE_TAG=${3:-latest}
LOCAL_IMAGE_NAME="ads-agent"

echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}Deploy to Amazon ECR${NC}"
echo -e "${GREEN}======================================${NC}"
echo ""
echo "Repository: ${ECR_REPOSITORY}"
echo "Region: ${AWS_REGION}"
echo "Tag: ${IMAGE_TAG}"
echo ""

# ============================================================================
# Step 1: Get AWS Account ID
# ============================================================================
echo -e "${YELLOW}[1/7] Getting AWS Account ID...${NC}"
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

if [ -z "$AWS_ACCOUNT_ID" ]; then
    echo -e "${RED}✗ Failed to get AWS Account ID${NC}"
    echo "Make sure AWS CLI is configured correctly"
    exit 1
fi

echo "AWS Account ID: ${AWS_ACCOUNT_ID}"
echo -e "${GREEN}✓ Account ID retrieved${NC}"
echo ""

# ============================================================================
# Step 2: Build ECR URI
# ============================================================================
ECR_URI="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPOSITORY}"
echo -e "${YELLOW}[2/7] ECR URI: ${ECR_URI}${NC}"
echo ""

# ============================================================================
# Step 3: Check if ECR repository exists, create if not
# ============================================================================
echo -e "${YELLOW}[3/7] Checking ECR repository...${NC}"

if aws ecr describe-repositories --repository-names ${ECR_REPOSITORY} --region ${AWS_REGION} >/dev/null 2>&1; then
    echo "Repository exists"
else
    echo "Repository doesn't exist, creating..."
    aws ecr create-repository \
        --repository-name ${ECR_REPOSITORY} \
        --region ${AWS_REGION} \
        --image-scanning-configuration scanOnPush=true \
        --encryption-configuration encryptionType=AES256
    echo -e "${GREEN}✓ Repository created${NC}"
fi
echo ""

# ============================================================================
# Step 4: Authenticate Docker to ECR
# ============================================================================
echo -e "${YELLOW}[4/7] Authenticating Docker to ECR...${NC}"
aws ecr get-login-password --region ${AWS_REGION} | \
    docker login --username AWS --password-stdin ${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com

echo -e "${GREEN}✓ Docker authenticated to ECR${NC}"
echo ""

# ============================================================================
# Step 6: Tag image for ECR
# ============================================================================
echo -e "${YELLOW}[6/7] Tagging image for ECR...${NC}"
docker tag ${LOCAL_IMAGE_NAME}:${IMAGE_TAG} ${ECR_URI}:${IMAGE_TAG}

# Also tag as latest
docker tag ${LOCAL_IMAGE_NAME}:${IMAGE_TAG} ${ECR_URI}:latest

echo -e "${GREEN}✓ Image tagged${NC}"
echo ""

# ============================================================================
# Step 7: Push image to ECR
# ============================================================================
echo -e "${YELLOW}[7/7] Pushing image to ECR...${NC}"
docker push ${ECR_URI}:${IMAGE_TAG}
docker push ${ECR_URI}:latest

echo -e "${GREEN}✓ Image pushed to ECR${NC}"
echo ""

# ============================================================================
# Summary
# ============================================================================
echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}Deployment Complete! ✓${NC}"
echo -e "${GREEN}======================================${NC}"
echo ""
echo "Image Details:"
echo "  Repository: ${ECR_REPOSITORY}"
echo "  URI: ${ECR_URI}"
echo "  Tag: ${IMAGE_TAG}"
echo ""
echo "Next Steps:"
echo "  1. Run deploy_agent.py to create the AgentCore runtime"
echo "     python deploy_agent.py"
echo ""
echo "  2. Or manually create runtime using AWS CLI/Console with:"
echo "     Image URI: ${ECR_URI}:${IMAGE_TAG}"
echo ""
echo "To verify the image in ECR:"
echo "  aws ecr describe-images --repository-name ${ECR_REPOSITORY} --region ${AWS_REGION}"
echo ""