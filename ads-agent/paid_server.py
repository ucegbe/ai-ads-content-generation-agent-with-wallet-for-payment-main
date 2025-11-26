import os
from typing import Any, Literal, Optional, List

import requests
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, field_validator
from strands import Agent
from strands_tools import generate_image as generate_image_tool
from tavily import TavilyClient
from x402.fastapi.middleware import require_payment
from x402.types import EIP712Domain, TokenAmount, TokenAsset
import boto3
import json
import base64
import uuid
from datetime import datetime

# Load environment variables
load_dotenv()

# Get configuration from environment
ADDRESS = os.getenv("ADDRESS")  # Receiving Payment address
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY")  # OpenWeather API key
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")  # Tavily API key
HOST = os.getenv("HOST", "0.0.0.0")  # Defaults to localhost
PORT = int(os.getenv("PORT", 4021))
BUCKET = os.getenv("SELLER_BUCKET")
# Validate required environment variables
if not ADDRESS:
    raise ValueError("Missing required environment variable: ADDRESS")
if not BUCKET:
    raise ValueError("Missing required environment variable: SELLER_BUCKET")

# ============================================================================
# PYDANTIC MODELS
# ============================================================================


class ContentRequest(BaseModel):
    """Request model for content generation."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="The prompt describing what images to generate",
    )

    @field_validator("query")
    @classmethod
    def validate_query(cls, v):
        """Validate that query is not empty or whitespace only."""
        if not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()

    model_config = ConfigDict(
        json_schema_extra={"example": {"query": "Generate 3 images of a sunset over mountains"}}
    )


class WeatherRequest(BaseModel):
    """Request model for weather data."""

    city: str = Field(
        ..., min_length=1, max_length=100, description="City name (e.g., 'London' or 'London,UK')"
    )
    units: str | None = Field(
        default="metric", description="Units of measurement: 'metric', 'imperial', or 'standard'"
    )

    @field_validator("city")
    @classmethod
    def validate_city(cls, v):
        """Validate that city is not empty."""
        if not v.strip():
            raise ValueError("City cannot be empty or whitespace only")
        return v.strip()

    @field_validator("units")
    @classmethod
    def validate_units(cls, v):
        """Validate that units are valid."""
        if v not in ["metric", "imperial", "standard"]:
            raise ValueError("Units must be metric, imperial, or standard")
        return v

    model_config = ConfigDict(
        json_schema_extra={"example": {"city": "London,UK", "units": "metric"}}
    )


class TavilySearchRequest(BaseModel):
    """Request model for Tavily search."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="The search query to execute with Tavily",
    )
    topic: Literal["general", "news", "finance"] = Field(
        default="general",
        description="Category of search: 'news' for real-time updates, 'general' for broader searches, 'finance' for finance-related queries",
    )
    search_depth: Literal["basic", "advanced"] = Field(
        default="basic",
        description="'advanced' retrieves more relevant sources, 'basic' provides generic content snippets",
    )
    chunks_per_source: int = Field(
        default=5,
        ge=1,
        le=5,
        description="Maximum number of relevant chunks per source (only when search_depth is 'advanced')",
    )
    max_results: int = Field(
        default=5, ge=0, le=20, description="Maximum number of search results to return"
    )
    time_range: Optional[Literal["day", "week", "month", "year", "d", "w", "m", "y"]] = Field(
        default=None, description="Time range to filter results"
    )
    days: int = Field(
        default=7,
        ge=1,
        description="Number of days back from current date (only for 'news' topic)",
    )
    include_answer: bool = Field(
        default=False, description="Include AI-generated answer to the query"
    )
    include_raw_content: bool = Field(
        default=False,
        description="Include cleaned and parsed HTML content of each search result",
    )

    @field_validator("query")
    @classmethod
    def validate_query(cls, v):
        """Validate that query is not empty or whitespace only."""
        if not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "query": "latest developments in AI",
                "topic": "news",
                "search_depth": "advanced",
                "max_results": 5,
                "time_range": "week",
            }
        }
    )


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def generate_images_with_bedrock_and_s3(
    query: str,
    num_images: int = 1,
    s3_bucket_name: str = "mm-fsi-fix",
    s3_prefix: str = "generated-images/",
    model_id: str = "stability.stable-image-ultra-v1:1",
    image_format: str = "png",
    width: int = 1024,
    height: int = 1024,
    cfg_scale: float = 7.0,
    steps: int = 30,
    seed: Optional[int] = 1,
    presigned_url_expiration: int = 3600,
    aws_region: str = "us-west-2"
) -> List[str]:
    """
    Generate images using AWS Bedrock Converse API, save to S3, and return presigned URLs.
    
    Args:
        prompt (str): Text prompt for image generation
        num_images (int): Number of images to generate (default: 1)
        s3_bucket_name (str): S3 bucket name to save images
        s3_prefix (str): S3 key prefix for organizing images
        model_id (str): Bedrock model ID for image generation
        image_format (str): Output image format (png, jpeg)
        width (int): Image width in pixels
        height (int): Image height in pixels
        cfg_scale (float): Classifier-free guidance scale
        steps (int): Number of inference steps
        seed (int): Random seed for reproducible results
        presigned_url_expiration (int): Presigned URL expiration time in seconds
        aws_region (str): AWS region
        
    Returns:
        List[str]: Array of presigned URLs for the generated images
        
    Raises:
        Exception: If any step in the process fails
    """
    
    if not s3_bucket_name:
        raise ValueError("s3_bucket_name is required")
    
    # Initialize AWS clients
    try:
        bedrock_client = boto3.client('bedrock-runtime', region_name=aws_region)
        s3_client = boto3.client('s3', region_name=aws_region)
        print(f"Initialized AWS clients for region: {aws_region}")
    except Exception as e:
        print(f"Failed to initialize AWS clients: {str(e)}")
        raise
    
    presigned_urls = []
    prompts = query.split(",")
    
    for i,prompt in enumerate(prompts):
        try:
            # Generate unique filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            unique_id = str(uuid.uuid4())[:8]
            filename = f"{timestamp}_{unique_id}_{i+1}.{image_format}"
            s3_key = f"{s3_prefix.rstrip('/')}/{filename}"
            
            print(f"Generating image {i+1} with prompt: {prompt[:50]}...")
            if model_id.startswith("stability.stable"):
                # Stability AI Stable Diffusion format
                request_body = {
                    "prompt": prompt,
                }
                    
            elif model_id.startswith("amazon."):
                # Amazon Titan Image format
                request_body = {
                    "taskType": "TEXT_IMAGE",
                    "textToImageParams": {
                        "text": prompt,
                        "negativeText": "ugly"
                    },
                    "imageGenerationConfig": {
                        "numberOfImages": 1,
                        "width": width,
                        "height": height,
                        "cfgScale": cfg_scale,
                        "seed": seed + i if seed is not None else None
                    }
                }
            else:
                # Generic format - adjust based on your specific model
                request_body = {
                    "prompt": prompt,
                    "width": width,
                    "height": height,
                    "num_images": 1
                }
            
            # Call Bedrock Converse API
            response = bedrock_client.invoke_model(
                modelId=model_id,
                body=json.dumps(request_body),
                contentType='application/json',
                accept='application/json'
            )
            
            # Parse response
            response_body = json.loads(response["body"].read().decode("utf-8"))
            print(f"Successfully generated image {i+1}")
            
            # Extract image data (format varies by model)
            image_data = None
            if model_id.startswith("stability.stable"):
                image_data = response_body['images'][0]
            elif model_id.startswith("amazon.titan"):
                if 'images' in response_body and len(response_body['images']) > 0:
                    image_data = response_body['images'][0]
            
            if not image_data:
                raise ValueError(f"No image data found in response for image {i+1}")
            
            # Decode base64 image
            image_bytes = base64.b64decode(image_data)
            print(f"Decoded image {i+1}, size: {len(image_bytes)} bytes")
            
            # Upload to S3
            s3_client.put_object(
                Bucket=s3_bucket_name,
                Key=s3_key,
                Body=image_bytes,
                ContentType=f'image/{image_format}',
                Metadata={
                    'prompt': prompt[:1000],  # Truncate if too long
                    'model_id': model_id,
                    'generated_at': timestamp,
                    'image_index': str(i+1)
                }
            )
            print(f"Uploaded image {i+1} to S3: s3://{s3_bucket_name}/{s3_key}")
            
            # Generate presigned URL
            presigned_url = s3_client.generate_presigned_url(
                'get_object',
                Params={'Bucket': s3_bucket_name, 'Key': s3_key},
                ExpiresIn=presigned_url_expiration
            )
            
            presigned_urls.append(presigned_url)
            print(f"Generated presigned URL for image {i+1}")
            
        except Exception as e:
            print(f"Error generating image {i+1}: {str(e)}")
            # You can choose to continue with other images or raise the exception
            # For now, we'll continue and log the error
            continue
    
    if not presigned_urls:
        raise Exception("Failed to generate any images")
    
    print(f"Successfully generated {len(presigned_urls)} images")
    return presigned_urls


def get_weather_data(city: str, units: str = "metric") -> dict[str, Any]:
    """Fetch weather data from OpenWeather API.

    Args:
        city: City name
        units: Units of measurement (metric, imperial, or standard)

    Returns:
        Weather data from OpenWeather API

    Raises:
        HTTPException: If the API request fails

    """
    base_url = "https://api.openweathermap.org/data/2.5/weather"
    params = {"q": city, "appid": OPENWEATHER_API_KEY, "units": units}

    try:
        response = requests.get(base_url, params=params, timeout=(30, 30))
        response.raise_for_status()  # Raise an exception for HTTP errors (4xx or 5xx)
        weather_data = response.json()
        return weather_data
    except requests.exceptions.Timeout:
        print(f"Timeout error fetching weather data for {city}")
        return f"Timeout error fetching weather data for {city}"
    except requests.exceptions.RequestException as e:
        print(f"Error fetching weather data: {e}")
        return f"Error fetching weather data: {e}"


def tavily_search(
    query: str,
    topic: Literal["general", "news", "finance"] = "general",
    search_depth: Literal["basic", "advanced"] = "basic",
    chunks_per_source: int = 5,
    max_results: int = 5,
    time_range: Optional[Literal["day", "week", "month", "year", "d", "w", "m", "y"]] = None,
    days: int = 7,
    include_answer: bool = False,
    include_raw_content: bool = False,
) -> Optional[dict]:
    """
    Perform a search using the Tavily API with extended options.

    Args:
        query: The search query to execute with Tavily
        topic: Category of the search ('general', 'news', or 'finance')
        search_depth: Depth of search ('basic' or 'advanced')
        chunks_per_source: Maximum number of relevant chunks per source (1-5)
        max_results: Maximum number of search results (0-20)
        time_range: Time range to filter results
        days: Number of days back for news topic (>= 1)
        include_answer: Include AI-generated answer
        include_raw_content: Include raw HTML content

    Returns:
        Dictionary containing search results or error message

    Raises:
        ValueError: If invalid parameter values are provided
    """
    # Input validation
    if chunks_per_source not in range(1, 6):
        raise ValueError("chunks_per_source must be between 1 and 5")
    if max_results not in range(0, 21):
        raise ValueError("max_results must be between 0 and 20")
    if days < 1:
        raise ValueError("days must be 1 or greater")

    try:
        # Initialize the Tavily client
        tavily_client = TavilyClient(api_key=TAVILY_API_KEY)

        # Prepare the search parameters
        search_params = {
            "query": query,
            "topic": topic,
            "search_depth": search_depth,
            "chunks_per_source": chunks_per_source,
            "max_results": max_results,
            "include_raw_content": include_raw_content,
            "include_answer": include_answer,
        }

        # Add optional parameters if provided
        if time_range:
            search_params["time_range"] = time_range
        if topic == "news":
            search_params["days"] = days

        # Perform the search
        response = tavily_client.search(**search_params)

        return response

    except Exception as e:
        # Handle any exceptions that occur during the process
        print(f"Tavily search error: {str(e)}")
        return {"error": str(e), "results": []}


# ============================================================================
# FASTAPI APP INITIALIZATION
# ============================================================================

# Initialize FastAPI app
app = FastAPI(
    title="Payment-Gated API",
    description="API with payment requirements for different endpoints",
    version="1.0.0",
)


# ============================================================================
# PAYMENT MIDDLEWARE CONFIGURATION
# ============================================================================

# Apply payment middleware to image generator endpoint
app.middleware("http")(
    require_payment(
        path="/image_generator",
        price=TokenAmount(
            amount="1",
            asset=TokenAsset(
                address="0x036CbD53842c5426634e7929541eC2318f3dCF7e",
                decimals=6,
                eip712=EIP712Domain(name="USDC", version="2"),
            ),
        ),
        pay_to_address=ADDRESS,
        network="base-sepolia",
        discoverable=True,
        description="Image generation service",
        input_schema={
            "body_type": "json",
            "body_fields": {
                "query": {
                    "type": "string",
                    "description": "The prompt describing what images to generate (e.g., 'Generate 3 images of a sunset over mountains')",
                    "required": True,
                }
            },
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {
                    "type": "boolean",
                    "description": "Whether the image generation was successful",
                },
                "content": {
                    "type": "string",
                    "description": "Comma-separated list of file paths to generated images",
                },
                "error": {"type": "string", "description": "Error message if success is false"},
            },
        },
    )
)


# Apply payment middleware to weather endpoint
app.middleware("http")(
    require_payment(
        path="/weather",
        price="$0.001",
        pay_to_address=ADDRESS,
        network="base-sepolia",
        discoverable=True,
        description="Weather information service",
        input_schema={
            "body_type": "json",
            "body_fields": {
                "city": {
                    "type": "string",
                    "description": "City name (e.g., 'London' or 'London,UK')",
                    "required": True,
                    "minLength": 1,
                    "maxLength": 100,
                },
                "units": {
                    "type": "string",
                    "description": "Units of measurement: 'metric', 'imperial', or 'standard'",
                    "enum": ["metric", "imperial", "standard"],
                    "default": "metric",
                },
            },
        },
    )
)


# Apply payment middleware to Tavily search endpoint
app.middleware("http")(
    require_payment(
        path="/search",
        price="$0.01",  # 1 cent per search
        pay_to_address=ADDRESS,
        network="base-sepolia",
        discoverable=True,
        description="Tavily web search service with AI-powered results",
        input_schema={
            "body_type": "json",
            "body_fields": {
                "query": {
                    "type": "string",
                    "description": "The search query to execute",
                    "required": True,
                    "minLength": 1,
                    "maxLength": 500,
                },
                "topic": {
                    "type": "string",
                    "description": "Category: 'general', 'news', or 'finance'",
                    "enum": ["general", "news", "finance"],
                    "default": "general",
                },
                "search_depth": {
                    "type": "string",
                    "description": "Search depth: 'basic' or 'advanced'",
                    "enum": ["basic", "advanced"],
                    "default": "basic",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum results to return (0-20)",
                    "minimum": 0,
                    "maximum": 20,
                    "default": 5,
                },
                "time_range": {
                    "type": "string",
                    "description": "Time range filter: 'day', 'week', 'month', 'year'",
                    "enum": ["day", "week", "month", "year", "d", "w", "m", "y"],
                },
            },
        },
        output_schema={
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "description": "Array of search results",
                },
                "answer": {
                    "type": "string",
                    "description": "AI-generated answer (if requested)",
                },
                "query": {"type": "string", "description": "The original search query"},
            },
        },
    )
)


# ============================================================================
# API ENDPOINTS
# ============================================================================


@app.get("/")
async def root() -> dict[str, str]:
    """Root endpoint with API information."""
    return {
        "message": "Payment-Gated API",
        "version": "1.0.0",
        "endpoints": {
            "image_generator": "POST /image_generator - 1 USDC - Generate AI images",
            "weather": "POST /weather - $0.001 - Get weather information",
            "search": "POST /search - $0.01 - Tavily web search",
        },
    }


@app.post("/image_generator")
async def generate_images(request: ContentRequest) -> dict[str, Any]:
    """Generate images based on the provided query.

    Requires payment of 1 USDC.

    Args:
        request: ContentRequest with query field

    Returns:
        Dictionary containing the generated image paths

    """
    try:
        result = generate_images_with_bedrock_and_s3(request.query, s3_bucket_name=BUCKET)
        return {
            "success": True,
            "content": "\n\n".join(result),
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
        }


@app.post("/weather")
async def get_weather(request: WeatherRequest) -> dict[str, Any]:
    """Get current weather information for a specified city.

    Requires payment of $0.001.

    Args:
        request: WeatherRequest with city and optional units

    Returns:
        Dictionary containing current weather data or error

    """
    print(f"Weather request for city: {request.city}, units: {request.units}")

    try:
        weather_data = get_weather_data(request.city, request.units)

        # Parse the OpenWeather API response
        weather_response = {
            "success": True,
            "temperature": weather_data["main"]["temp"],
            "feels_like": weather_data["main"]["feels_like"],
            "temp_min": weather_data["main"]["temp_min"],
            "temp_max": weather_data["main"]["temp_max"],
            "pressure": weather_data["main"]["pressure"],
            "humidity": weather_data["main"]["humidity"],
            "description": weather_data["weather"][0]["description"],
            "wind_speed": weather_data["wind"]["speed"],
            "clouds": weather_data["clouds"]["all"],
            "city": weather_data["name"],
            "country": weather_data["sys"]["country"],
        }

        print(f"Weather data retrieved successfully for {request.city}")
        return weather_response

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
        }


@app.post("/search")
async def search(request: TavilySearchRequest) -> dict[str, Any]:
    """Perform a web search using Tavily API.

    Requires payment of $0.01.

    Args:
        request: TavilySearchRequest with search parameters

    Returns:
        Dictionary containing search results and optional AI-generated answer

    """
    print(
        f"Tavily search request - Query: '{request.query}', "
        f"Topic: {request.topic}, Depth: {request.search_depth}"
    )

    try:
        # Perform the search
        search_results = tavily_search(
            query=request.query,
            topic=request.topic,
            search_depth=request.search_depth,
            chunks_per_source=request.chunks_per_source,
            max_results=request.max_results,
            time_range=request.time_range,
            days=request.days,
            include_answer=request.include_answer,
            include_raw_content=request.include_raw_content,
        )

        if "error" in search_results:
            return {
                "success": False,
                "error": search_results["error"],
                "query": request.query,
            }

        # Format the response
        response = {
            "success": True,
            "query": request.query,
            "topic": request.topic,
            "search_depth": request.search_depth,
            "results_count": len(search_results.get("results", [])),
            "results": search_results.get("results", []),
        }

        # Add answer if available
        if request.include_answer and "answer" in search_results:
            response["answer"] = search_results["answer"]

        print(f"Tavily search completed - Found {response['results_count']} results")
        return response

    except ValueError as ve:
        print(f"Validation error: {str(ve)}")
        return {
            "success": False,
            "error": f"Validation error: {str(ve)}",
            "query": request.query,
        }
    except Exception as e:
        print(f"Error during Tavily search: {str(e)}")
        return {
            "success": False,
            "error": str(e),
            "query": request.query,
        }


# ============================================================================
# SERVER STARTUP
# ============================================================================

if __name__ == "__main__":
    print("=" * 70)
    print("🚀 Starting Payment-Gated API Server")
    print("=" * 70)
    print(f"📍 Host: {HOST}")
    print(f"🔌 Port: {PORT}")
    print(f"💰 Payment Address: {ADDRESS}")
    print(f"🌐 Payment Network: base-sepolia")
    print("=" * 70)
    print("Available Endpoints:")
    print("  • POST /image_generator - 100 USDC")
    print("  • POST /weather - $0.001 USDC")
    print("  • POST /search - $0.01 USDC")
    print("=" * 70)

    uvicorn.run(app, host=HOST, port=PORT, log_level="info")