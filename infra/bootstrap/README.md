# Bootstrap

Done once, by a person with admin access to the AWS account. Everything after this goes through the pipeline.

```bash
terraform init -backend=false
terraform apply            # first time only: comment out the backend line, so the state starts locally
terraform init -migrate-state -backend-config=bucket=slabwood-tfstate-552687213402 -backend-config=key=bootstrap/bootstrap.tfstate -backend-config=region=eu-north-1 -backend-config=use_lockfile=true
```

API Gateway also needs its own role in the account. Check that it exists, and only make it if it is missing:

```bash
aws iam get-role --role-name AWSServiceRoleForAPIGateway
aws iam create-service-linked-role --aws-service-name ops.apigateway.amazonaws.com
```

GitHub signs in with a short-lived token (OIDC). No AWS keys are stored anywhere. Only the environment `production`, which only `main` can use, may take the role.
