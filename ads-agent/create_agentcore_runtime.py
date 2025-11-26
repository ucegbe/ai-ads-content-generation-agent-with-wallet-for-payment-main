import boto3
import logging
from typing import Dict, Optional, Union
from botocore.exceptions import ClientError
import uuid
import datetime
import json

logger = logging.getLogger(__name__)

class DateTimeEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime.datetime):
            return obj.isoformat()
        return super().default(obj)

class BedrockAgentRuntimeManager:
    """
    Manager class for Amazon Bedrock AgentCore Runtime with create/update functionality.
    """

    def __init__(self, region_name: str = 'us-east-1'):
        """
        Initialize the Bedrock AgentCore Runtime Manager.

        Args:
            region_name (str): AWS region name for the client
        """
        self.client = boto3.client('bedrock-agentcore-control', region_name=region_name)

    def create_or_update_runtime(
        self,
        runtime_name: str,
        container_uri: str,
        role_arn: str,
        environment_variables: Dict[str, str],
        description: Optional[str] = None,
        idle_timeout: Optional[int] = None,
        max_lifetime: Optional[int] = None,
        tags: Optional[Dict[str, str]] = None,
        client_token: Optional[str] = None
    ) -> Dict:
        """
        Create or update a Bedrock AgentCore Runtime with HTTP protocol and PUBLIC network.

        Args:
            runtime_name (str): Name of the runtime (pattern: [a-zA-Z][a-zA-Z0-9_]{0,47})
            container_uri (str): URI of the container image in ECR
            role_arn (str): IAM role ARN with necessary permissions
            environment_variables (Dict[str, str]): Environment variables for the runtime
            description (str, optional): Description of the runtime
            idle_timeout (int, optional): Idle session timeout in seconds
            max_lifetime (int, optional): Maximum lifetime in seconds
            tags (Dict[str, str], optional): Tags for the runtime
            client_token (str, optional): Idempotency token

        Returns:
            Dict: Response from create or update operation

        Raises:
            ValueError: If invalid parameters are provided
            ClientError: If AWS API call fails
        """

        # Validate runtime name pattern
        if not self._validate_runtime_name(runtime_name):
            raise ValueError(
                "Runtime name must match pattern [a-zA-Z][a-zA-Z0-9_]{0,47}"
            )

        # Check if runtime exists
        existing_runtime = self._get_runtime_by_name(runtime_name)

        if existing_runtime:
            logger.info(f"Runtime '{runtime_name}' exists. Updating...")
            return self._update_runtime(
                existing_runtime['agentRuntimeId'],
                container_uri,
                role_arn,
                environment_variables,
                description,
                idle_timeout,
                max_lifetime
            )
        else:
            logger.info(f"Runtime '{runtime_name}' does not exist. Creating...")
            return self._create_runtime(
                runtime_name,
                container_uri,
                role_arn,
                environment_variables,
                description,
                idle_timeout,
                max_lifetime,
                tags,
                client_token
            )

    def _create_runtime(
        self,
        runtime_name: str,
        container_uri: str,
        role_arn: str,
        environment_variables: Dict[str, str],
        description: Optional[str],
        idle_timeout: Optional[int],
        max_lifetime: Optional[int],
        tags: Optional[Dict[str, str]],
        client_token: Optional[str]
    ) -> Dict:
        """Create a new AgentCore Runtime."""

        # Build the request payload
        create_params = {
            'agentRuntimeName': runtime_name,
            'agentRuntimeArtifact': {
                'containerConfiguration': {
                    'containerUri': container_uri
                }
            },
            'roleArn': role_arn,
            'networkConfiguration': {
                'networkMode': 'PUBLIC'
            },
            'protocolConfiguration': {
                'serverProtocol': 'HTTP'
            },
            'environmentVariables': environment_variables
        }

        # Add optional parameters
        if description:
            create_params['description'] = description

        if idle_timeout or max_lifetime:
            lifecycle_config = {}
            if idle_timeout:
                lifecycle_config['idleRuntimeSessionTimeout'] = idle_timeout
            if max_lifetime:
                lifecycle_config['maxLifetime'] = max_lifetime
            create_params['lifecycleConfiguration'] = lifecycle_config

        if tags:
            create_params['tags'] = tags

        if client_token:
            create_params['clientToken'] = client_token
        else:
            create_params['clientToken'] = str(uuid.uuid4())

        try:
            response = self.client.create_agent_runtime(**create_params)
            logger.info(f"Successfully created runtime: {response['agentRuntimeId']}")
            return response

        except ClientError as e:
            logger.error(f"Failed to create runtime: {e}")
            raise

    def _update_runtime(
        self,
        runtime_id: str,
        container_uri: str,
        role_arn: str,
        environment_variables: Dict[str, str],
        description: Optional[str],
        idle_timeout: Optional[int],
        max_lifetime: Optional[int]
    ) -> Dict:
        """Update an existing AgentCore Runtime."""

        # Build the update payload
        update_params = {
            'agentRuntimeId': runtime_id,
            'agentRuntimeArtifact': {
                'containerConfiguration': {
                    'containerUri': container_uri
                }
            },
            'roleArn': role_arn,
            'networkConfiguration': {
                'networkMode': 'PUBLIC'
            },
            'protocolConfiguration': {
                'serverProtocol': 'HTTP'
            },
            'environmentVariables': environment_variables
        }

        # Add optional parameters
        if description:
            update_params['description'] = description

        if idle_timeout or max_lifetime:
            lifecycle_config = {}
            if idle_timeout:
                lifecycle_config['idleRuntimeSessionTimeout'] = idle_timeout
            if max_lifetime:
                lifecycle_config['maxLifetime'] = max_lifetime
            update_params['lifecycleConfiguration'] = lifecycle_config

        try:
            response = self.client.update_agent_runtime(**update_params)
            logger.info(f"Successfully updated runtime: {runtime_id}")
            return response

        except ClientError as e:
            logger.error(f"Failed to update runtime: {e}")
            raise

    def _get_runtime_by_name(self, runtime_name: str) -> Optional[Dict]:
        """Get runtime by name if it exists."""
        try:
            # List all runtimes and find by name
            response = self.client.list_agent_runtimes(maxResults=100)
            # print(response.keys())

            for runtime in response.get('agentRuntimes', []):
                # print(runtime.get('agentRuntimeName'))
                if runtime.get('agentRuntimeName') == runtime_name:
                    # Get full details
                    return self.client.get_agent_runtime(
                        agentRuntimeId=runtime['agentRuntimeId']
                    )

            return None

        except ClientError as e:
            if e.response['Error']['Code'] == 'ResourceNotFoundException':
                return None
            else:
                logger.error(f"Error checking for existing runtime: {e}")
                raise

    def _validate_runtime_name(self, name: str) -> bool:
        """Validate runtime name against AWS pattern."""
        import re
        pattern = r'^[a-zA-Z][a-zA-Z0-9_]{0,47}$'
        return bool(re.match(pattern, name))

    def get_runtime_status(self, runtime_name: str) -> Optional[str]:
        """Get the current status of a runtime by name."""
        runtime = self._get_runtime_by_name(runtime_name)
        return runtime.get('status') if runtime else None

    def delete_runtime(self, runtime_name: str) -> Dict:
        """Delete a runtime by name."""
        runtime = self._get_runtime_by_name(runtime_name)
        if not runtime:
            raise ValueError(f"Runtime '{runtime_name}' not found")

        try:
            response = self.client.delete_agent_runtime(
                agentRuntimeId=runtime['agentRuntimeId']
            )
            logger.info(f"Successfully deleted runtime: {runtime_name}")
            return response

        except ClientError as e:
            logger.error(f"Failed to delete runtime: {e}")
            raise


# Convenience function for easy usage
def manage_bedrock_runtime(
    runtime_name: str,
    container_uri: str,
    role_arn: str,
    environment_variables: Dict[str, str],
    description: Optional[str] = None,
    region: str = 'us-east-1',
    idle_timeout: Optional[int] = None,
    max_lifetime: Optional[int] = None,
    tags: Optional[Dict[str, str]] = None
) -> Dict:
    """
    Convenience function to create or update a Bedrock AgentCore Runtime.

    Args:
        runtime_name (str): Name of the runtime
        container_uri (str): ECR container URI
        role_arn (str): IAM role ARN
        environment_variables (Dict[str, str]): Environment variables
        description (str, optional): Runtime description
        region (str): AWS region
        idle_timeout (int, optional): Idle timeout in seconds
        max_lifetime (int, optional): Max lifetime in seconds
        tags (Dict[str, str], optional): Tags for the runtime

    Returns:
        Dict: AWS API response
    """
    manager = BedrockAgentRuntimeManager(region_name=region)
    return manager.create_or_update_runtime(
        runtime_name=runtime_name,
        container_uri=container_uri,
        role_arn=role_arn,
        environment_variables=environment_variables,
        description=description,
        idle_timeout=idle_timeout,
        max_lifetime=max_lifetime,
        tags=tags
    )

if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Manage Bedrock AgentCore Runtime")
    parser.add_argument("--runtime-name", required=True, help="Name of the runtime")
    parser.add_argument("--container-uri", required=True, help="ECR container URI")
    parser.add_argument("--role-arn", required=True, help="IAM role ARN")
    parser.add_argument("--env-vars", required=True, help="Environment variables as JSON string")
    parser.add_argument("--description", help="Runtime description")
    parser.add_argument("--region", default="us-east-1", help="AWS region")
    parser.add_argument("--idle-timeout", type=int, help="Idle timeout in seconds")
    parser.add_argument("--max-lifetime", type=int, help="Max lifetime in seconds")
    parser.add_argument("--tags", help="Tags as JSON string")

    args = parser.parse_args()

    # Parse JSON strings
    environment_variables = json.loads(args.env_vars)
    tags = json.loads(args.tags) if args.tags else None

    try:
        result = manage_bedrock_runtime(
            runtime_name=args.runtime_name,
            container_uri=args.container_uri,
            role_arn=args.role_arn,
            environment_variables=environment_variables,
            description=args.description,
            region=args.region,
            idle_timeout=args.idle_timeout,
            max_lifetime=args.max_lifetime,
            tags=tags
        )
        print(json.dumps(result, cls=DateTimeEncoder, indent=2))
    except Exception as e:
        print(f"Error: {str(e)}")