"""AWS Lambda entry point: serves the Flask app through a Lambda function URL."""
from apig_wsgi import make_lambda_handler

from app import app

handler = make_lambda_handler(app, binary_support=True)
