# Autonomous AI Advertising Agent with Crypto Payments

An AI agent that creates complete advertising campaigns while autonomously paying for premium services using cryptocurrency via the X402 payment protocol.

<img src="ads-agent.png" width="800px">

## Overview

### Architecture

The sample demonstrates integration between multiple systems:
- **Strands AI Framework** → Agent reasoning and tool orchestration
- **Coinbase AgentKit** → Blockchain wallet and transaction management  
- **X402 Protocol** → HTTP-based micropayment standard for API access
- **External APIs** → Payment-gated image generation and weather services

### Key Features

- **Economic Agency**: AI agent manages its own budget and purchases services autonomously
- **Crypto-Native Payments**: Uses USDC on Base Sepolia testnet for service payments
- **Multi-Service Integration**: Combines weather data and AI image generation for enhanced campaigns
- **Complete Campaign Generation**: Produces ready-to-deploy HTML advertising assets

## Prerequisites

- [CDP API Key ID, Secret and Wallet Secret](https://portal.cdp.coinbase.com/access/api)
- [OpenWeather API key](https://openweathermap.org/guide)


## Setup

In your EC2 terminal or any terminal with the appropiate AWS permissions:

1. **Build Docker Image:**

   ```bash
   chmod +x build_image_.sh
   ./build_image_.sh
   ```
   >**Note**: This takes up to 30 mins.

2. **Push Image to ECR:**

   ```bash
   chmod +x deploy_to_ecr.sh
   ./deploy_to_ecr.sh
   ```

3. **Configure environment variables:**
   
   ```bash
   nano .env
   ```
   # Fill .env with your configuration:
   - CDP_API_KEY_ID=cdp-api-key
   - CDP_API_KEY_SECRET=cdp-secret
   - CDP_WALLET_SECRET=cdp-wallet-secret
   - ADDRESS=coinbase-receiving-wallet-address:sellers-wallet
   - OPENWEATHER_API_KEY=openweather-key

   >**Note:** Make sure there is no empty newline in your `.env` file and the values of each env key is not wrapped in qoutes (`""`).
   
4. **Update Secret Values in Secret Manager**

   ```bash
   chmod +x update_secrets.sh
   ./update_secrets.sh $SECRETS_ARN
   ```
5. **Create AgentCore Runtime**

   First, copy the `Cloudfront URL` from the output of the deploy Cloudformation template. You can find this value under the output key `ApplicationURL`.
   Then set the URL as an env variable by running this command:
   ```bash
   export CLOUDFRONT_URL=<url of cloudfront copied from cloudformation template>
   ```

   Then run the following to create the AgentCore Runtime:

   ```bash
   chmod +x create_agent_script.sh
   ./create_agent_script.sh \
      --runtime-name "ads_agent" \
      --container-uri "$ECR_REPOSITORY_URI:latest" \
      --role-arn "$AGENT_CORE_ROLE_ARN" \
      --env-vars "{\"SECRET_NAME\": \"$SECRET_NAME\", \"BASE_URL\": \"$CLOUDFRONT_URL\", \"BUCKET_NAME\": \"$BUYER_BUCKET\"}" \
      --description "My AI ads agent runtime" \
      --region "$AWS_DEFAULT_REGION" \
      --tags '{"Environment": "Test", "Project": "AdsAgent"}'
   ```

   Copy the **AgentRuntime ARN** in the response. This will be set as an env variable before running the chatbot

6. **Start Server**
   ```bash
   tmux new -s server
   python3 paid_server.py
   ctrl b+d (OR command b+d on Mac) "to exit the session"
   ```

   To navigate back into the session, use `tmux attach -t server` command.

7. **Start Chatbot**
   ```bash
   export SESSION_ID="qwertyuioplkjhgfdsazxcvbnm0987654321qwetu" # OR any other 33+ alphanumerical caharcters
   export AGENT_ARN="<copy from the output of create_agent_script.sh run>"
   python3 chatbot.py
   ```

## Ask the chatbot to engage in the Web3 ecosystem!

**Example interaction:**
- "Generate an ad for ice cream shop promotion in Miami for social-media platform"
- "generate a short ad for smat watches for elderly people on instagram"

## Example Output

The agent produces:
- Weather-responsive ad copy based on real-time conditions
- AI-generated imagery for campaigns saved in **output** directory
- Complete HTML files with embedded visuals saved in **ad_campaign** dir
- Multi-platform advertising assets (social media, display, email)

## View Campaign

The Ad campaign is stored in Amazon S3. To view the files on your machine, execute the following command:
```bash
aws s3 sync s3://$BUYER_BUCKET/campaign/ .
```
- Navigate into the `ad_campaign` dir to see the HTML ads file
- Navigate into the `output` dir to see the genrated images

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| API key errors | Missing environment variables | Verify all required keys in `.env` |
| Image generation fails | Payment server not running | Start `paid_server.py` first |
| Missing required environment variables: CDP_API_KEY_ID ... | Environment config file not set OR empty newline or ("") used for values | Folow instructions 3 and 4 above |

---