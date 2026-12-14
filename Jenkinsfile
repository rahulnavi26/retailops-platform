
pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        timeout(time: 60, unit: 'MINUTES')
        skipDefaultCheckout(true)
    }

    environment {
        PYTHONUNBUFFERED = '1'
        PIP_DISABLE_PIP_VERSION_CHECK = '1'
        PIP_NO_INPUT = '1'
    }

    stages {

        stage('Checkout') {
            steps {
                checkout scm

                script {
                    env.GIT_SHA = sh(
                        script: 'git rev-parse --short=12 HEAD',
                        returnStdout: true
                    ).trim()

                    env.IMAGE_TAG = "ci-${BUILD_NUMBER}-${env.GIT_SHA}"
                }

                echo "Git commit: ${env.GIT_SHA}"
                echo "Image tag: ${env.IMAGE_TAG}"
            }
        }

        stage('Verify Jenkins Agent') {
            steps {
                sh '''
                    set -eu

                    python3.12 --version
                    git --version
                    docker --version
                    trivy --version
                    docker info --format 'Docker Server: {{.ServerVersion}}'
                '''
            }
        }

        stage('Install Dependencies') {
            steps {
                sh '''
                    set -eu

                    python3.12 -m venv .venv-ci

                    .venv-ci/bin/python -m pip install \
                        -r requirements-dev.txt
                '''
            }
        }

        stage('Code Quality') {
            steps {
                sh '''
                    set -eu

                    .venv-ci/bin/ruff check common services

                    .venv-ci/bin/ruff format --check common services
                '''
            }
        }

        stage('Unit Tests') {
            steps {
                sh '''
                    set -eu

                    PYTHON="$WORKSPACE/.venv-ci/bin/python" \
                        ./scripts/test-all.sh
                '''
            }
        }

        stage('Source Security') {
            steps {
                sh '''
                    set -eu

                    .venv-ci/bin/bandit -r common services -ll

                    .venv-ci/bin/pip-audit -r requirements-dev.txt
                '''
            }
        }

        stage('Filesystem Security') {
            steps {
                sh '''
                    set -eu

                    trivy fs \
                        --ignorefile .trivyignore.yaml \
                        --scanners vuln,misconfig \
                        --severity HIGH,CRITICAL \
                        --exit-code 1 \
                        --no-progress \
                        .
                '''
            }
        }

        stage('Build Docker Images') {
            steps {
                sh '''
                    set -eu

                    for service in customer product order payment notification
                    do
                        IMAGE="retailops/${service}-service:${IMAGE_TAG}"

                        echo "Building $IMAGE"

                        docker build \
                            --pull \
                            -t "$IMAGE" \
                            "services/${service}-service"
                    done
                '''
            }
        }

        stage('Image Security Scan') {
            steps {
                sh '''
                    set -eu

                    mkdir -p build/trivy

                    for service in customer product order payment notification
                    do
                        IMAGE="retailops/${service}-service:${IMAGE_TAG}"

                        echo "Scanning $IMAGE"

                        trivy image \
                            --ignorefile .trivyignore.yaml \
                            --scanners vuln \
                            --severity HIGH,CRITICAL \
                            --format json \
                            --output "build/trivy/${service}.json" \
                            "$IMAGE"

                        echo "Checking critical vulnerabilities..."

                        trivy image \
                            --ignorefile .trivyignore.yaml \
                            --scanners vuln \
                            --severity CRITICAL \
                            --exit-code 1 \
                            --no-progress \
                            "$IMAGE"
                    done
                '''
            }
        }
    }

    post {
        always {
            archiveArtifacts(
                artifacts: 'build/trivy/*.json',
                allowEmptyArchive: true,
                fingerprint: true
            )
        }

        success {
            echo 'RetailOps CI pipeline completed successfully.'
        }

        failure {
            echo 'RetailOps CI pipeline failed. Check the failed stage.'
        }
    }
}
