# Contributing to T-Rex Claw OS

Thanks for your interest in contributing!

## How to Contribute

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/my-feature`
3. Make your changes
4. Test locally: `sudo bash install.sh`
5. Commit: `git commit -m "Add my feature"`
6. Push: `git push origin feature/my-feature`
7. Open a Pull Request

## Development Setup

```bash
git clone https://github.com/Mr-Process/t-rex-claw.git
cd t-rex-claw
cp .env.template .env
sudo bash install.sh
```

## Code Style

- Shell scripts: Use `shellcheck` for linting
- Python: Follow PEP 8
- HTML/CSS: 2-space indentation

## Reporting Issues

Open an issue with:
- Steps to reproduce
- Expected vs actual behavior
- OS and Docker version

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
