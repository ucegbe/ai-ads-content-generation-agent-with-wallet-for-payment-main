#!/bin/bash

# ============================================================================
# Build and Test Script for Bedrock AgentCore Runtime Agent
# Multi-Platform Build using Docker Buildx
# ============================================================================
#
# This script builds the Docker image for multiple platforms and tests locally
#
# Usage: 
#   ./build_and_test.sh                    # Build for ARM64 only (default)
#   ./build_and_test.sh --multi-platform   # Build for both AMD64 and ARM64
#   ./build_and_test.sh --amd64            # Build for AMD64 only
#
# ============================================================================

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
IMAGE_NAME="ads-agent"
IMAGE_TAG="latest"
CONTAINER_NAME="ads-agent-test"
PORT=8080
BUILDX_BUILDER="multiarch-builder"

# Default platform
BUILD_PLATFORM="linux/arm64"
MULTI_PLATFORM=false
TEST_LOCALLY=true

# Parse command line arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --multi-platform)
            BUILD_PLATFORM="linux/amd64,linux/arm64"
            MULTI_PLATFORM=true
            TEST_LOCALLY=false
            shift
            ;;
        --amd64)
            BUILD_PLATFORM="linux/amd64"
            shift
            ;;
        --arm64)
            BUILD_PLATFORM="linux/arm64"
            shift
            ;;
        --no-test)
            TEST_LOCALLY=false
            shift
            ;;
        *)
            echo "Unknown option: $1"
            echo "Usage: $0 [--multi-platform|--amd64|--arm64] [--no-test]"
            exit 1
            ;;
    esac
done

echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}Bedrock AgentCore Agent Build & Test${NC}"
echo -e "${GREEN}Multi-Platform Build with Buildx${NC}"
echo -e "${GREEN}======================================${NC}"
echo ""
echo -e "${BLUE}Build Platform: ${BUILD_PLATFORM}${NC}"
echo -e "${BLUE}Multi-Platform: ${MULTI_PLATFORM}${NC}"
echo -e "${BLUE}Test Locally: ${TEST_LOCALLY}${NC}"
echo ""

# ============================================================================
# Step 0: Setup Docker Buildx
# ============================================================================
echo -e "${YELLOW}[0/7] Setting up Docker Buildx...${NC}"

# Check if buildx is available
if ! docker buildx version &> /dev/null; then
    echo -e "${RED}✗ Docker Buildx is not available${NC}"
    echo "Please install Docker Buildx or update Docker to a newer version"
    exit 1
fi

# Check if builder exists, create if not
if ! docker buildx inspect ${BUILDX_BUILDER} &> /dev/null; then
    echo "Creating new buildx builder: ${BUILDX_BUILDER}"
    docker buildx create \
        --name ${BUILDX_BUILDER} \
        --driver docker-container \
        --use \
        --bootstrap
else
    echo "Using existing buildx builder: ${BUILDX_BUILDER}"
    docker buildx use ${BUILDX_BUILDER}
fi

# Inspect and bootstrap the builder
docker buildx inspect --bootstrap

echo -e "${GREEN}✓ Buildx setup complete${NC}"
echo ""

# ============================================================================
# Step 1: Clean up existing containers and images (if testing locally)
# ============================================================================
if [ "$TEST_LOCALLY" = true ]; then
    echo -e "${YELLOW}[1/7] Cleaning up existing containers...${NC}"
    docker stop ${CONTAINER_NAME} 2>/dev/null || true
    docker rm ${CONTAINER_NAME} 2>/dev/null || true
    echo -e "${GREEN}✓ Cleanup complete${NC}"
    echo ""
else
    echo -e "${YELLOW}[1/7] Skipping cleanup (multi-platform build)${NC}"
    echo ""
fi

# ============================================================================
# Step 2: Build Docker image with Buildx
# ============================================================================
echo -e "${YELLOW}[2/7] Building Docker image with buildx...${NC}"
echo "Image: ${IMAGE_NAME}:${IMAGE_TAG}"
echo "Platform(s): ${BUILD_PLATFORM}"
echo ""

if [ "$MULTI_PLATFORM" = true ]; then
    # Multi-platform build (cannot load to local Docker)
    echo -e "${BLUE}Building for multiple platforms...${NC}"
    echo -e "${BLUE}Note: Multi-platform images cannot be loaded locally${NC}"
    echo -e "${BLUE}Use --push flag to push to registry or build single platform for local testing${NC}"
    echo ""

    docker buildx build \
        --platform ${BUILD_PLATFORM} \
        -t ${IMAGE_NAME}:${IMAGE_TAG} \
        -f Dockerfile \
        --progress=plain \
        .

    echo ""
    echo -e "${GREEN}✓ Multi-platform Docker image built successfully${NC}"
    echo -e "${YELLOW}⚠ Image not loaded to local Docker (multi-platform limitation)${NC}"
    echo -e "${YELLOW}⚠ To push to registry, add --push flag to buildx command${NC}"
else
    # Single platform build (can load to local Docker)
    echo -e "${BLUE}Building for single platform: ${BUILD_PLATFORM}${NC}"
    echo ""

    docker buildx build \
        --platform ${BUILD_PLATFORM} \
        -t ${IMAGE_NAME}:${IMAGE_TAG} \
        -f Dockerfile \
        --load \
        --progress=plain \
        .

    echo ""
    echo -e "${GREEN}✓ Docker image built and loaded successfully${NC}"
fi

echo ""

# ============================================================================
# Step 3: Check image details
# ============================================================================
if [ "$TEST_LOCALLY" = true ]; then
    echo -e "${YELLOW}[3/7] Image details:${NC}"
    docker images ${IMAGE_NAME}:${IMAGE_TAG}

    # Show architecture
    ARCH=$(docker image inspect ${IMAGE_NAME}:${IMAGE_TAG} --format='{{.Architecture}}')
    echo ""
    echo -e "${BLUE}Image Architecture: ${ARCH}${NC}"
    echo ""
else
    echo -e "${YELLOW}[3/7] Skipping image details (not loaded locally)${NC}"
    echo ""
fi

# Exit here if not testing locally
if [ "$TEST_LOCALLY" = false ]; then
    echo -e "${GREEN}======================================${NC}"
    echo -e "${GREEN}Build Complete!${NC}"
    echo -e "${GREEN}======================================${NC}"
    echo ""
    echo -e "${YELLOW}Multi-platform build completed successfully${NC}"
    echo ""
    echo "To push to a registry:"
    echo "  docker buildx build \\"
    echo "    --platform ${BUILD_PLATFORM} \\"
    echo "    -t your-registry/${IMAGE_NAME}:${IMAGE_TAG} \\"
    echo "    --push \\"
    echo "    ."
    echo ""
    echo "To build and test locally, use:"
    echo "  $0 --arm64  # or --amd64 depending on your host"
    echo ""
    exit 0
fi