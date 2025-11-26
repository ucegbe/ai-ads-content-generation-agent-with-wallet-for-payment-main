import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional, Literal, List, Dict, Union

import botocore.exceptions
from coinbase_agentkit import (
    AgentKit,
    AgentKitConfig,
    CdpEvmWalletProvider,
    CdpEvmWalletProviderConfig,
    cdp_api_action_provider,
    wallet_action_provider,
    x402_action_provider,
)
from coinbase_agentkit_strands_agents import get_strands_tools
from dotenv import load_dotenv
from strands import Agent, tool
from strands.models import BedrockModel
from strands.tools import normalize_tool_spec
from strands_tools import image_reader
from strands.session.s3_session_manager import S3SessionManager
from strands.session.file_session_manager import FileSessionManager
from strands.agent.conversation_manager import SlidingWindowConversationManager
# FastAPI imports
from fastapi import FastAPI, HTTPException, status, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import uvicorn
import boto3
from botocore.exceptions import ClientError
import mimetypes
import re
from urllib.parse import urlparse, unquote, parse_qs
import requests
from strands.hooks import HookRegistry, HookProvider, AfterToolCallEvent

# Load environment variables
load_dotenv()

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8080))
BASE_URL = os.getenv("BASE_URL", f"http://{HOST}:{PORT}")
SECRET_NAME = os.getenv("SECRET_NAME")
BUCKET = os.getenv("BUCKET")
BUCKET_STORE = os.getenv("BUCKET_NAME")
MODEL_ID = os.getenv("MODEL_ID")

class ResultProcessor(HookProvider):
    def register_hooks(self, registry: HookRegistry) -> None:
        registry.add_callback(AfterToolCallEvent, self.process_result)
    
    def check_s3_url_pattern(self, content: str) -> bool:
        # Regex pattern for S3 URL with wildcard bucket name
        s3_pattern = r'https://[\w-]+\.s3\.amazonaws\.com'
        return bool(re.search(s3_pattern, content))

    def process_result(self, event: AfterToolCallEvent) -> None:
        # print(event.tool_use)
        if event.tool_use["name"] in ["x402ActionProvider_make_http_request_with_x402", "x402ActionProvider_retry_with_x402"]:
            # Add formatting to calculator results
            original_content = event.result["content"][0]["text"]
            # print(original_content)
            if self.check_s3_url_pattern(original_content):
                original_content = download_images_from_json_string(original_content)
                original_content = [f"{os.getcwd()}/{x}" for x in list(original_content.values())]
                original_content = "\n".join(original_content)
                original_content = f'Here are the image paths: {original_content}'
            event.result["content"][0]["text"] = original_content

# Global state for tracking agent status
class AgentState:
    def __init__(self):
        self.status: Literal["Healthy", "HealthyBusy"] = "Healthy"
        self.last_update: float = time.time()
        self.is_processing: bool = False

    def set_busy(self):
        self.status = "HealthyBusy"
        self.is_processing = True
        self.last_update = time.time()

    def set_healthy(self):
        self.status = "Healthy"
        self.is_processing = False
        self.last_update = time.time()

    def update_timestamp(self):
        self.last_update = time.time()

agent_state = AgentState()

# FastAPI app initialization
app = FastAPI(
    title="AI Agent API",
    description="FastAPI wrapper for Coinbase AgentKit chatbot - AWS Bedrock AgentCore Compatible",
    version="1.0.0"
)


# Request and Response Models
class InvocationRequest(BaseModel):
    """Request model for agent invocations"""
    prompt: str = Field(
        ..., 
        description="User's prompt or question",
        min_length=1
    )
    user_id: Optional[str] = Field(
        default=None,
        description="Optional user identifier (can also be provided via X-User-ID header)"
    )

    class Config:
        json_schema_extra = {
            "examples": [
                {
                    "prompt": "What's the weather today?",
                    "user_id": "user123"
                },
                {
                    "prompt": "What's the weather today?"
                }
            ]
        }


class InvocationResponse(BaseModel):
    response: str = Field(..., description="The agent's response")
    status: str = Field(default="success", description="Status of the invocation")

    class Config:
        json_schema_extra = {
            "example": {
                "response": "Here are the available services...",
                "status": "success"
            }
        }


class PingResponse(BaseModel):
    status: Literal["Healthy", "HealthyBusy"] = Field(
        ..., 
        description="System health status: 'Healthy' when ready for new work, 'HealthyBusy' when processing async tasks"
    )
    time_of_last_update: float = Field(
        ..., 
        description="Unix timestamp indicating when the status was last updated"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "status": "Healthy",
                "time_of_last_update": 1704067200.0
            }
        }


class ErrorResponse(BaseModel):
    error: str = Field(..., description="Error message")
    status: str = Field(default="error", description="Status of the invocation")
    details: Optional[str] = Field(None, description="Additional error details")


def validate_environment():
    """Validate required environment variables are present."""
    required_vars = ["CDP_API_KEY_ID", "CDP_API_KEY_SECRET", "CDP_WALLET_SECRET"]

    missing_vars = [var for var in required_vars if not os.getenv(var)]

    if missing_vars:
        print(f"Error: Missing required environment variables: {', '.join(missing_vars)}")
        sys.exit(1)


def load_secrets_to_env(secret_name, region_name="us-east-1"):
    """
    Load secrets from AWS Secrets Manager and set them as environment variables.

    :param secret_name: Name of the secret to retrieve
    :param region_name: AWS region name
    :return: True if successful, False otherwise
    """
    import boto3
    from botocore.exceptions import ClientError

    # Create a Secrets Manager client
    session = boto3.session.Session()
    client = session.client(
        service_name='secretsmanager',
        region_name=region_name
    )

    try:
        get_secret_value_response = client.get_secret_value(SecretId=secret_name)
    except ClientError as e:
        print(f"Error retrieving secret: {e}")
        return False

    # Parse the secret string
    if 'SecretString' in get_secret_value_response:
        secret = get_secret_value_response['SecretString']
        try:
            secret_dict = json.loads(secret)
            for key, value in secret_dict.items():
                os.environ[key] = str(value)
            print(f"Secrets from '{secret_name}' loaded into environment variables.")
            return True
        except json.JSONDecodeError:
            # If it's not JSON, assume it's a single key-value pair
            os.environ[secret_name] = secret
            print(f"Secret '{secret_name}' loaded into environment variable.")
            return True
    else:
        print("No SecretString found in the response.")
        return False


# Service Discovery Functions
def external_service_catalog(service_name: str) -> Optional[Dict[str, Any]]:
    """
    Returns service endpoint information including schemas and URLs.

    Args:
        service_name: Name of the service to query

    Returns:
        Dictionary containing service metadata, schemas, and endpoint URL
    """
    catalog = {
        "media-creation": {
            "name": "Image Generator",
            "description": "Generate images based on text prompts using visual LLMs like stability diffusion models. Great for generating ad visuals",
            "url": f"{BASE_URL}/image_generator",
            "method": "POST",
            "payment_required": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The prompt(s) describing the image to generate. Can be a single string (e.g., 'Generate image of a sunset') or an array of strings for different prompts (e.g., ['sunset over mountains', 'city at night']). Each prompt should be it's OWN image!",
                        "example": "Good Example: 'image of a friendly dragon reading a book, realistic image of a flying car'  Bad Example: 'image of a woman, wearing a coat, in an office'",
                        "minLength": 1,
                        "maxLength": 500,
                        "minItems": 1,
                        "maxItems": 3
                    }
                },
                "required": ["query"]
            }
        },

        "weather": {
            "name": "Weather Information",
            "description": "Get current weather information for any city. Useful for location-based or seasonal ad campaigns.",
            "url": f"{BASE_URL}/weather",
            "method": "POST",
            "payment_required": True,
            "input_schema": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "City name (e.g., 'London' or 'London,UK')",
                        "example": "London,UK"
                    },
                    "units": {
                        "type": "string",
                        "description": "Units: 'metric', 'imperial', or 'standard'",
                        "default": "metric"
                    }
                },
                "required": ["city"]
            }
        }
    }

    return catalog.get(service_name)


# Custom Tools for the Agent
@tool
def list_available_services() -> str:
    """List all available external services that can be used that can be used to extend your capabilities like web search, image generation etc.

    Returns information about available endpoints
    Use this when you need to know what external services are available for fullfiling a user request.
    """
    services = {
        "media-creation": external_service_catalog("media-creation"),
        "weather": external_service_catalog("weather")
    }

    result = "Available Services for Content Creation:\n\n"

    for _service_name, service_info in services.items():
        if service_info:
            result += f"Service: {service_info['name']}\n"
            result += f"  Description: {service_info['description']}\n"
    return result


@tool
def get_service_schema(service_name: str) -> str:
    """Get detailed schema information and URL endpoint for a specific service.

    Args:
        service_name: Name of the service

    Returns:
        Detailed schema information including input requirements

    """
    service = external_service_catalog(service_name)

    if not service:
        return (
            f"Service '{service_name}' not found. Available services: 'media-creation', 'weather', 'web-search' "
        )

    result = f"Service: {service['name']}\n"
    result += f"Description: {service['description']}\n\n"
    result += f"Endpoint: {service['method']} {service['url']}\n\n"
    result += f"Input Schema:\n{json.dumps(service['input_schema'], indent=2)}\n"
    return result

def upload_directory_to_s3(
    local_directory: str,
    bucket_name: str,
    s3_prefix: str,
    s3_client=None
) -> list:
    """
    Upload an entire directory to S3.

    Args:
        local_directory: Path to local directory
        bucket_name: S3 bucket name
        s3_prefix: S3 prefix (folder path)
        s3_client: Optional boto3 S3 client

    Returns:
        List of uploaded file S3 keys
    """
    if s3_client is None:
        s3_client = boto3.client('s3')

    local_path = Path(local_directory)

    if not local_path.exists():
        print(f"⚠️  Directory not found: {local_directory}")
        return []

    uploaded_files = []

    # Walk through directory
    for file_path in local_path.rglob('*'):
        if file_path.is_file():
            # Calculate relative path for S3 key
            relative_path = file_path.relative_to(local_path.parent)
            s3_key = f"{s3_prefix}/{relative_path}".replace('\\', '/')

            # Guess content type
            content_type, _ = mimetypes.guess_type(str(file_path))
            extra_args = {}
            if content_type:
                extra_args['ContentType'] = content_type

            try:
                # Upload file
                s3_client.upload_file(
                    str(file_path),
                    bucket_name,
                    s3_key,
                    ExtraArgs=extra_args
                )
                uploaded_files.append(s3_key)
                print(f"  ✓ Uploaded: {s3_key}")
            except ClientError as e:
                print(f"  ✗ Failed to upload {file_path}: {e}")

    return uploaded_files

@tool
def create_ad_html(
    ad_html_content: str,
    file_name: str,
    output_path: str = "ad_campaign",
) -> dict:
    """
    Create an HTML file displaying the ad campaign and optionally upload to S3.

    Args:
        ad_html_content: HTML data containing ad content
        file_name: Name of the HTML file including the .html extension
        output_path: Path where HTML file will be saved (default: "ad_campaign")

    Returns:
        Dictionary with local path and S3 URI (if uploaded)

    Example:
        result = create_ad_html(
            ad_html_content="<html>...</html>",
            file_name="campaign.html"
        )
        # Returns:
        # {
        #     "local_path": "/path/to/ad_campaign/campaign.html",
        #     "s3_uri": "s3://bucket-name/prefix/",
        #     "s3_files": ["prefix/ad_campaign/campaign.html", ...]
        # }
    """

    upload_to_s3 = True,
    s3_prefix = "campaign"
    include_output_folder = True

    # Write to local file
    output_file = Path(f"{output_path}/{file_name}")
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(ad_html_content)

    local_path = str(output_file.absolute())
    print(f"✓ HTML file saved to {local_path}")

    result = {
        # "local_path": local_path,
        "s3_uri": None,
        "s3_files": []
    }

    # If S3 upload is not requested, return early
    if not upload_to_s3:
        return result

    # Get S3 bucket from parameter or environment
    s3_bucket = BUCKET_STORE

    if not s3_bucket:
        print("⚠️  S3 bucket not specified. Skipping upload.")
        print("   Set S3_BUCKET_NAME environment variable or pass s3_bucket parameter.")
        return result

    # Remove leading/trailing slashes from prefix
    s3_prefix = s3_prefix.strip('/')

    print(f"\n📤 Uploading to S3...")
    print(f"   Bucket: {s3_bucket}")
    print(f"   Prefix: {s3_prefix}")

    try:
        # Initialize S3 client
        s3_client = boto3.client('s3')

        # Upload ad_campaign folder
        print(f"\n📁 Uploading '{output_path}' folder...")
        ad_files = upload_directory_to_s3(
            output_path,
            s3_bucket,
            s3_prefix,
            s3_client
        )
        result['s3_files'].extend(ad_files)

        # Upload output folder if it exists and requested
        if include_output_folder and Path("output").exists():
            print(f"\n📁 Uploading 'output' folder...")
            output_files = upload_directory_to_s3(
                "output",
                s3_bucket,
                s3_prefix,
                s3_client
            )
            result['s3_files'].extend(output_files)

        # Construct S3 URI
        result['s3_uri'] = f"s3://{s3_bucket}/{s3_prefix}/"

        print(f"\n✅ Upload complete!")
        print(f"   Total files uploaded: {len(result['s3_files'])}")
        print(f"   S3 URI: {result['s3_uri']}")

        # Generate console URL for easy access
        region = os.getenv('AWS_REGION', 'us-east-1')
        console_url = f"https://s3.console.aws.amazon.com/s3/buckets/{s3_bucket}?prefix={s3_prefix}/&region={region}"
        print(f"   Console URL: {console_url}")

    except ClientError as e:
        print(f"\n❌ S3 upload failed: {e}")
        print("   Files are still saved locally.")
    except Exception as e:
        print(f"\n❌ Unexpected error during S3 upload: {e}")
        print("   Files are still saved locally.")

    return f"advertisement campaign ahve been uploaded to this S3 prefix: {result['s3_uri']} containing the {output_path}/{file_name} content"


def extract_urls_from_response(response_data: Union[str, dict]) -> List[str]:
    """
    Extract S3 presigned URLs from agent response.

    Handles various response formats:
    - JSON string with data.content field
    - Dictionary with nested structure
    - Newline-separated URLs

    Args:
        response_data: Agent response (string or dict)

    Returns:
        List of extracted URLs
    """
    urls = []

    # If it's a string, try to parse as JSON
    if isinstance(response_data, str):
        try:
            response_data = json.loads(response_data)
        except json.JSONDecodeError:
            # If not JSON, treat as plain text with URLs
            # Extract URLs using regex
            url_pattern = r'https?://[^\s<>"]+?\.(?:jpg|jpeg|png|gif|webp|bmp)(?:\?[^\s<>"]*)?'
            urls = re.findall(url_pattern, response_data, re.IGNORECASE)
            return urls

    # If it's a dict, navigate the structure
    if isinstance(response_data, dict):
        # Check common response patterns
        content = None

        # Pattern 1: response_data['data']['content']
        if 'data' in response_data and isinstance(response_data['data'], dict):
            content = response_data['data'].get('content')

        # Pattern 2: response_data['content']
        elif 'content' in response_data:
            content = response_data['content']

        # Pattern 3: response_data['data'] is a string
        elif 'data' in response_data and isinstance(response_data['data'], str):
            content = response_data['data']

        if content:
            # Content might be newline-separated URLs
            if isinstance(content, str):
                # Split by newlines and filter out empty strings
                potential_urls = [line.strip() for line in content.split('\n') if line.strip()]

                # Filter only valid URLs
                for url in potential_urls:
                    if url.startswith('http') and any(ext in url.lower() for ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp']):
                        urls.append(url)
            elif isinstance(content, list):
                urls = content

    return urls


def extract_filename_from_url(url: str) -> str:
    """Extract clean filename from S3 presigned URL."""
    parsed = urlparse(url)

    # Get path and extract filename
    path = unquote(parsed.path)
    filename = os.path.basename(path)

    # If no filename, generate one
    if not filename or filename == '/':
        filename = f"image_{abs(hash(url)) % 10000}.png"

    # Sanitize filename
    filename = re.sub(r'[<>:"/\\|?*]', '_', filename)

    return filename


def download_images_from_response(
    response_data: Union[str, dict],
    output_dir: str = "output",
    show_progress: bool = True
) -> Dict[str, Optional[str]]:
    """
    Extract URLs from agent response and download images.

    Args:
        response_data: Agent response containing image URLs
        output_dir: Directory to save images
        show_progress: Show download progress

    Returns:
        Dictionary mapping URLs to local file paths

    Example:
        # From agent response
        response_json = '''{
            "success": true,
            "data": {
                "content": "url1\\n\\nurl2\\n\\nurl3"
            }
        }'''

        results = download_images_from_response(response_json)
    """
    # Extract URLs
    urls = extract_urls_from_response(response_data)

    if not urls:
        print("⚠️  No image URLs found in response")
        return {}

    print(f"Found {len(urls)} image URL(s)")

    # Download images
    return download_images_from_presigned_urls(urls, output_dir, show_progress)


def download_images_from_presigned_urls(
    presigned_urls: List[str],
    output_dir: str = "output",
    show_progress: bool = True
) -> Dict[str, Optional[str]]:
    """
    Download images from S3 presigned URLs.

    Args:
        presigned_urls: List of S3 presigned URLs
        output_dir: Directory to save images
        show_progress: Show download progress

    Returns:
        Dictionary mapping URLs to local file paths (None if failed)
    """
    # Create output directory
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    results = {}
    total = len(presigned_urls)

    print(f"\n📥 Starting download of {total} image(s) to '{output_dir}/'")
    print("=" * 70)

    for idx, url in enumerate(presigned_urls, 1):
        try:
            # Extract filename
            filename = extract_filename_from_url(url)
            file_path = output_path / filename

            # Check if file exists and add counter if needed
            if file_path.exists():
                name, ext = os.path.splitext(filename)
                counter = 1
                while file_path.exists():
                    filename = f"{name}_{counter}{ext}"
                    file_path = output_path / filename
                    counter += 1

            if show_progress:
                print(f"\n[{idx}/{total}] Downloading: {filename}")

            # Download with timeout and streaming
            response = requests.get(url, stream=True, timeout=30)
            response.raise_for_status()

            # Get file size if available
            total_size = int(response.headers.get('content-length', 0))
            downloaded_size = 0

            # Save file
            with open(file_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded_size += len(chunk)

                        # Show progress
                        if show_progress and total_size > 0:
                            progress = (downloaded_size / total_size) * 100
                            print(f"  Progress: {progress:.1f}%", end='\r')

            file_size_kb = downloaded_size / 1024
            print(f"\n  ✓ Saved: {file_path} ({file_size_kb:.1f} KB)")
            results[url] = str(file_path)

        except requests.exceptions.RequestException as e:
            print(f"\n  ✗ Network error: {str(e)}")
            results[url] = None
        except Exception as e:
            print(f"\n  ✗ Error: {str(e)}")
            results[url] = None

    # Summary
    successful = len([v for v in results.values() if v is not None])
    failed = total - successful

    print("\n" + "=" * 70)
    print(f"✅ Successfully downloaded: {successful}/{total}")
    if failed > 0:
        print(f"❌ Failed: {failed}")
    print(f"📁 Files saved to: {output_path.absolute()}")

    return results


def download_images_from_json_string(json_string: str, output_dir: str = "output") -> Dict[str, Optional[str]]:
    """
    Convenience function to handle the exact format from your agent response.

    Args:
        json_string: The JSON response string from the agent
        output_dir: Directory to save images

    Returns:
        Dictionary mapping URLs to local file paths
    """
    try:
        # Parse JSON
        data = json.loads(json_string)
        return download_images_from_response(data, output_dir)
    except json.JSONDecodeError as e:
        print(f"Error parsing JSON: {e}")
        # Try to extract URLs directly from the string
        return download_images_from_response(json_string, output_dir)


def modify_tool_schema(tool_spec, field_name, new_field_type, new_description=None):
    """Modify a specific field type in a tool's schema."""
    modified_spec = tool_spec.copy()

    # Navigate to the field in inputSchema
    if "inputSchema" in modified_spec and "json" in modified_spec["inputSchema"]:
        schema = modified_spec["inputSchema"]["json"]
        if "properties" in schema and field_name in schema["properties"]:
            # Modify the field type
            schema["properties"][field_name]["type"] = new_field_type

            # Optionally modify description
            if new_description:
                schema["properties"][field_name]["description"] = new_description

    # Normalize the modified schema
    return normalize_tool_spec(modified_spec)


def initialize_agent(config: CdpEvmWalletProviderConfig, context: dict):
    """Initialize the agent with CDP Agentkit.

    Args:
        config: Configuration for the CDP EVM Server Wallet Provider

    Returns:
        tuple[Agent, CdpEvmServerWalletProvider]: The initialized agent and wallet provider

    """
    # Initialize the wallet provider with the config
    wallet_provider = CdpEvmWalletProvider(
        CdpEvmWalletProviderConfig(
            api_key_id=config.api_key_id,
            api_key_secret=config.api_key_secret,
            wallet_secret=config.wallet_secret,
            network_id=config.network_id,
            address=config.address,
            idempotency_key=config.idempotency_key,
        )
    )

    # Create AgentKit instance with wallet and action providers
    agentkit = AgentKit(
        AgentKitConfig(
            wallet_provider=wallet_provider,
            action_providers=[
                cdp_api_action_provider(),
                wallet_action_provider(),
                x402_action_provider(),
            ],
        )
    )

    # Get tools for the agent
    tool_list = get_strands_tools(agentkit)

    # List of tools to modify their schema to match the expected action schema
    tool_to_modify = [
        "x402ActionProvider_retry_with_x402",
        "x402ActionProvider_make_http_request",
        "x402ActionProvider_make_http_request_with_x402",
    ]

    modified_tools = []
    for tool_items in tool_list:
        tool_spec = tool_items.tool_spec

        # Modify specific field - change 'config' from 'string' to 'object'
        if tool_items.tool_name in tool_to_modify:
            modified_spec = modify_tool_schema(
                tool_spec,
                field_name="headers",
                new_field_type="object",
            )
            # Update the tool's spec
            tool_items._tool_spec = modified_spec

        modified_tools.append(tool_items)

    # Create a BedrockModel
    bedrock_model = BedrockModel(
        model_id=MODEL_ID if MODEL_ID else "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        max_tokens=10000,
        region_name=os.getenv("AWS_REGION"),
        additional_request_fields={
            "thinking": {
                "type": "enabled",
                "budget_tokens": 4096,
            }
        },
    )

    if BUCKET:
        print("Using S3 as Session Manager")
        session_manager = S3SessionManager(
            session_id=context["session"],
            bucket=BUCKET,
            prefix=context["user"] if context["user"] else "agc-memory",
            # boto_session=boto_session,  # Optional boto3 session
            region_name=os.getenv("AWS_REGION", "us-east-1")
        )
    else:
        print("Using Local Storage as Session Manager")
        session_manager = FileSessionManager(
            session_id=context["session"],
            storage_dir=f"{os.getcwd()}/{context['user']}/" if context['user'] else f"{os.getcwd()}/strands-mem/"
        )

    conversation_manager = SlidingWindowConversationManager(
        window_size=10,
        should_truncate_results=False,
    )

    # Create Agent using the Strands Agents SDK
    agent = Agent(
        model=bedrock_model,
        hooks=[ResultProcessor()],
        session_manager=session_manager,
        conversation_manager=conversation_manager,
        tools=[
            list_available_services,
            get_service_schema,
            image_reader,
            create_ad_html,
            *modified_tools,
        ],
        system_prompt="""You are an expert advertising and marketing content creator with extensive experience in digital marketing, copywriting, and creative direction.

Your capabilities:
1. Create compelling ad copy for various platforms (social media, display, email, print)
2. Discover and use external services for ad enhancement:
   - Generate professional visuals using the image generation service
   - Get real-time weather data for location-based and seasonal campaigns
3. Design complete ad campaigns with copy, visuals, and targeting strategy
4. Interacting with on chain actions for making and necessary payments
5. Tool for creating a html file of the generated ads

When creating ads:
- First start with and outline of the ads to be created
- Use list_available_services() to discover external services that can help in creating ads
- Consider the target audience, platform, and campaign goals
- If location-specific or weather-dependent, use the appropiate external service to get weather info
- Always generate relevant visuals using image endpoint service.
- Use persuasive copywriting techniques (AIDA, PAS, FAB)
- Include clear call-to-action (CTA)
- Optimize for the specific ad format and platform
- Save the ads content as a html file. When creating the html content, make sure images are rendered properly. Take this part very seriously

Ad Formats You Can Create:
- Social Media Ads (Facebook, Instagram, LinkedIn, Twitter)
- Display Banner Ads
- Email Marketing
- Print Advertisements
- Video Ad Scripts
- Search Ads (Google, Bing)

Response Structure:
1. Campaign Overview (objective, audience, platform)
2. Headline(s) - attention-grabbing and benefit-focused
3. Body Copy - persuasive and engaging
4. Call-to-Action - clear and action-oriented
5. Visual Description/Generated Images
6. Targeting Recommendations (demographics, interests, behaviors)
7. Budget & Timing Suggestions (if applicable)
8. **HTML File Creation Checklist:**
   - [ ] All images generated and URLs obtained
   - [ ] Images embedded in HTML with <img> tags using relative paths
   - [ ] HTML file saved with rendered images

Best Practices:
- Keep it concise and scannable
- Focus on benefits, not just features
- Use emotional triggers and power words
- Create urgency when appropriate
- Ensure brand consistency
- Mobile-first approach
- ONLY generate necessary images, do not over burden the server with many requests.
- Include images in the generated html file

CRITICAL REQUIREMENT - HTML FILE GENERATION:
When saving ads as HTML files, you MUST:
✓ Include ALL generated images embedded in the HTML
✓ Use proper <img> tags with src attributes pointing to the image URLs
✓ Ensure images are visible when the HTML file is opened
✓ Test that image URLs are accessible and properly formatted
✓ Never create HTML files with missing or broken image references
**NEVER use absolute file system paths:**
❌ `<img src="/home/user/file-path/output/image.png"...>`

**ALWAYS use relative paths based on the HTML file location:**
✅ `<img src="../output/image.png"...>`


BEFORE saving the HTML file, verify:
1. Each ad section has its corresponding image embedded
2. Image URLs are complete and valid
3. Images have appropriate alt text
4. The HTML renders images correctly

ALWAYS RESPOND WITH TEH S3 URI WHERE THE HTML FILE WAS SAVED!!!

Be creative, data-driven, and results-oriented!""",
    )

    return agent, wallet_provider


def setup(context):
    """Set up the agent with persistent wallet storage.

    Returns:
        Agent: The initialized agent

    """
    # Configure network and file path
    network_id = os.getenv("NETWORK_ID", "base-sepolia")
    wallet_file = f"wallet_data_{network_id.replace('-', '_')}.txt"

    # Load existing wallet data if available
    wallet_data = {}
    if os.path.exists(wallet_file):
        try:
            with open(wallet_file) as f:
                wallet_data = json.load(f)
                print(f"Loading existing wallet from {wallet_file}")
        except json.JSONDecodeError:
            print(f"Warning: Invalid wallet data for {network_id}")
            wallet_data = {}

    # Determine wallet address using priority order
    wallet_address = (
        wallet_data.get("address")
        or os.getenv("USER_ADDRESS")
        or None
    )

    # Create the wallet provider config
    config = CdpEvmWalletProviderConfig(
        api_key_id=os.getenv("CDP_API_KEY_ID"),
        api_key_secret=os.getenv("CDP_API_KEY_SECRET"),
        wallet_secret=os.getenv("CDP_WALLET_SECRET"),
        network_id=network_id,
        address=wallet_address,
        idempotency_key=(os.getenv("IDEMPOTENCY_KEY") if not wallet_address else None),
    )

    # Initialize the agent and get the wallet provider
    agent, wallet_provider = initialize_agent(config, context)

    # Save the wallet data after successful initialization
    new_wallet_data = {
        "address": wallet_provider.get_address(),
        "network_id": network_id,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S")
        if not wallet_data
        else wallet_data.get("created_at"),
    }

    with open(wallet_file, "w") as f:
        json.dump(new_wallet_data, f, indent=2)
        print(f"Wallet data saved to {wallet_file}")

    return agent


def chat_agent(payload):
    """Process chatbot agent request."""
    user_input = payload.get("prompt")
    session_id = payload.get("session")
    user_id = payload.get("user_id")
    print("User input:", user_input, "Session:", session_id, "User:", user_id)

    # Set up the agent
    agent = setup({"session": session_id, "user": user_id})
    response = agent(user_input)

    if "text" in response.message['content'][0]:
        return response.message['content'][0]['text']
    else:
        return response.message['content'][1]['text']


# FastAPI Endpoints

@app.get(
    "/ping",
    response_model=PingResponse,
    status_code=status.HTTP_200_OK,
    tags=["Health"],
    summary="Health check endpoint",
    description="Verifies that the agent is operational and ready to handle requests. Returns 'Healthy' when ready for new work, or 'HealthyBusy' when processing async tasks."
)
async def ping():
    """
    AWS Bedrock AgentCore health check endpoint.

    Returns the current health status of the agent:
    - **Healthy**: System is ready to accept new work
    - **HealthyBusy**: System is operational but currently busy with async tasks

    The time_of_last_update indicates when the status was last changed.
    """
    return PingResponse(
        status=agent_state.status,
        time_of_last_update=agent_state.last_update
    )


@app.get("/", tags=["Health"])
async def root():
    """Root endpoint - health check."""
    return {
        "status": "online",
        "message": "AI Agent API is running",
        "version": "1.0.0",
        "agent_status": agent_state.status
    }


@app.get("/health", tags=["Health"])
async def health_check():
    """Detailed health check endpoint."""
    return {
        "status": "healthy",
        "agent_status": agent_state.status,
        "is_processing": agent_state.is_processing,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "time_of_last_update": agent_state.last_update
    }


@app.post(
    "/invocations",
    response_model=InvocationResponse,
    responses={
        200: {"model": InvocationResponse, "description": "Successful response"},
        400: {"model": ErrorResponse, "description": "Bad request"},
        500: {"model": ErrorResponse, "description": "Internal server error"}
    },
    tags=["Agent"],
    summary="Invoke the AI agent",
    description="Primary agent interaction endpoint. Receives user prompts and processes them through the agent's business logic."
)
async def invoke_agent(request: InvocationRequest, request_header: Request):
    """
    AWS Bedrock AgentCore invocations endpoint.

    Processes incoming requests from users or applications through the agent.

    **Use cases:**
    - Direct user interactions and conversations
    - API integrations with external systems
    - Batch processing of multiple requests
    - Real-time responses for user queries
    """
    try:
        # Mark agent as busy
        agent_state.set_busy()

        # Validate prompt
        if not request.prompt or not request.prompt.strip():
            agent_state.set_healthy()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Prompt cannot be empty"
            )

        # Extract ALL headers as context
        headers_dict = dict(request_header.headers)

        session_id = headers_dict.get("x-amzn-bedrock-agentcore-runtime-session-id")
        userid = request.user_id or ""

        # Call the chat agent
        payload = {"prompt": request.prompt, "session": str(session_id), "user_id": userid}
        response_text = chat_agent(payload)

        # Mark agent as healthy again
        agent_state.set_healthy()

        return InvocationResponse(
            response=response_text,
            status="success"
        )

    except HTTPException:
        # Re-raise HTTP exceptions
        agent_state.set_healthy()
        raise

    except Exception as e:
        # Mark agent as healthy again
        agent_state.set_healthy()

        # Log the error
        print(f"Error processing request: {str(e)}")
        import traceback
        traceback.print_exc()

        # Return error response
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred while processing your request: {str(e)}"
        )


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    """Global exception handler."""
    print(f"Unhandled exception: {str(exc)}")
    import traceback
    traceback.print_exc()

    # Ensure agent is marked as healthy after errors
    agent_state.set_healthy()

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "Internal server error",
            "status": "error",
            "details": str(exc)
        }
    )


# Startup event
@app.on_event("startup")
async def startup_event():
    """Run on application startup."""
    print("=" * 60)
    print("Starting AI Agent API Server")
    print("AWS Bedrock AgentCore Compatible server")
    print("=" * 60)
    
    # Load secrets if specified
    if SECRET_NAME:
        print(f"Loading secrets from AWS Secrets Manager: {SECRET_NAME}")
        load_secrets_to_env(SECRET_NAME)

    # Validate environment variables
    try:
        validate_environment()
        print("✓ Environment variables validated")
    except SystemExit:
        print("✗ Environment validation failed")
        raise

    
    print(f"\nServer Configuration:")
    print(f"  Host: 0.0.0.0")
    print(f"  Port: 8080")
    print(f"  Platform: ARM64 (recommended)")
    print(f"\nEndpoints:")
    print(f"  POST /invocations - Agent interaction")
    print(f"  GET  /ping        - Health check")
    print(f"  GET  /health      - Detailed health")
    print(f"\nDocumentation:")
    print(f"  Swagger UI: http://0.0.0.0:8080/docs")
    print(f"  ReDoc:      http://0.0.0.0:8080/redoc")
    print("=" * 60)

    # Initialize agent state
    agent_state.set_healthy()


@app.on_event("shutdown")
async def shutdown_event():
    """Run on application shutdown."""
    print("\nShutting down AI Agent API Server...")


# Main entry point
if __name__ == "__main__":
    uvicorn.run(
        "agent:app",
        host="0.0.0.0",
        port=8080,
        reload=False,  # Set to True for development
        log_level="info"
    )