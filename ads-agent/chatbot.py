import boto3
import json
import os
import sys
import botocore.exceptions
from botocore.config import Config
import re
from urllib.parse import urlparse
from botocore.exceptions import ClientError
from pathlib import Path

config = Config(
            read_timeout=600,  # Read timeout parameter (30 mins)
            connect_timeout=600,
            retries=dict(
                max_attempts=0  # Handle retries
            )
        )

client = boto3.client('bedrock-agentcore', region_name=os.getenv("AWS_REGION") or 'us-east-1', config=config)
AGENT_ARN = os.getenv("AGENT_ARN")
SESSION = os.getenv("SESSION_ID")
USER = os.getenv("USER_ID", "uche")


def validate_environment():
    """Validate required environment variables are present."""
    required_vars = ["AGENT_ARN", "SESSION_ID"]

    missing_vars = [var for var in required_vars if not os.getenv(var)]

    if missing_vars:
        print(f"Error: Missing required environment variables: {', '.join(missing_vars)}")
        sys.exit(1)


def run_chat_mode():
    """Run the agent interactively based on user input."""

    # ANSI color codes
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    RESET = '\033[0m'
    BOLD = '\033[1m'

    print(f"{BOLD}Starting chat mode... Type 'exit' to end.{RESET}")
    
    while True:
        try:
            user_input = input(f"\n{BOLD}{CYAN}Prompt: {RESET}")
            if user_input.lower() == "exit":
                print(f"{YELLOW}Goodbye!{RESET}")
                break
            if not user_input.strip():
                continue

            payload = json.dumps({"prompt": user_input,
                          "user_id": USER
                         })
    
            response = client.invoke_agent_runtime(
                agentRuntimeArn=AGENT_ARN,
                runtimeSessionId=SESSION,  # Must be 33+ chars
                payload=payload,
                qualifier="DEFAULT" # Optional
            )
            response_body = response['response'].read()
            response_data = json.loads(response_body)['response']

            # Your existing code
            pattern = r's3://[\w.-]+(?:/[\w.-]+)*/?(?:[\w.-]+\.[\w]+)?'
            
            # Find all matches
            matches = re.findall(pattern, response_data)
            
            # if matches:
            #     # print("Extracted S3 URI(s):")
            #     for i, uri in enumerate(matches, 1):
            #         # print(f"{i}. {uri}")
            #         if i == 1:
            #             # Call the new function for each URI
            #             extract_and_sync_s3(uri)
            # else:
            #     pass            
     
            # Run agent with the user's input in chat mode
            print(response_data)
            print(f"\n{MAGENTA}-------------------{RESET}")

        except KeyboardInterrupt:
            print(f"\n{YELLOW}Goodbye Agent!{RESET}")
            sys.exit(0)


def main():
    """Start the chatbot agent."""
    try:
        # Validate environment
        validate_environment()
        
        run_chat_mode()

    except botocore.exceptions.NoCredentialsError:
        print("\n❌ AWS Credentials Error:")
        print("Unable to locate AWS credentials. Please ensure you have:")
        print("  1. Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY environment variables, OR")
        print("  2. Set AWS_BEARER_TOKEN_BEDROCK environment variable, OR")
        print("  3. Configured AWS credentials file (~/.aws/credentials), OR")
        print("  4. Set up an IAM role (if running on AWS infrastructure)")
        print(
            "\nFor more information, visit: https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html"
        )
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nShutdown requested...")
    except Exception as e:
        print(f"Fatal error: {e}")
        sys.exit(1)


def print_banner():
    """Display a box-style banner for the application."""
    title = "Egbe X402 with AgentCore Runtime and Strands"
    width = len(title) + 4

    print("╔" + "═" * width + "╗")
    print("║" + " " * width + "║")
    print("║  " + title + "  ║")
    print("║" + " " * width + "║")
    print("╚" + "═" * width + "╝")


if __name__ == "__main__":
    print_banner()
    main()