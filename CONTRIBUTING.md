# Contributing to Clientst0r

First off, thank you for considering contributing to Clientst0r! 🐕

This document provides guidelines for contributing to the project. Luna the GSD has helped review these guidelines to ensure they're clear and effective.

## 📋 Table of Contents

- [Code of Conduct](#code-of-conduct)
- [How Can I Contribute?](#how-can-i-contribute)
- [Pull Request Process](#pull-request-process)
- [Coding Standards](#coding-standards)
- [Testing](#testing)
- [Documentation](#documentation)

## 🤝 Code of Conduct

This project adheres to a Code of Conduct. By participating, you are expected to uphold this code. Please report unacceptable behavior to agit8or@agit8or.net.

## 🎯 How Can I Contribute?

### Reporting Bugs

Before creating bug reports, please check existing issues. When creating a bug report, include:

- **Clear title and description**
- **Steps to reproduce**
- **Expected vs actual behavior**
- **Environment details** (OS, Python version, database version)
- **Screenshots** (if applicable)
- **Error logs** (with sensitive data removed)

### Suggesting Enhancements

Enhancement suggestions are tracked as GitHub issues. When creating an enhancement suggestion, include:

- **Clear title and description**
- **Use case** - Why is this enhancement needed?
- **Proposed solution**
- **Alternative solutions** considered
- **Additional context** or screenshots

### Your First Code Contribution

Unsure where to begin? Look for issues labeled:
- `good first issue` - Simple issues for beginners
- `help wanted` - Issues where we need community help
- `documentation` - Documentation improvements

### Pull Requests

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Make your changes
4. Write or update tests
5. Update documentation
6. Commit your changes (`git commit -m 'Add amazing feature'`)
7. Push to the branch (`git push origin feature/amazing-feature`)
8. Open a Pull Request

## 📝 Pull Request Process

### Before Submitting

1. **Ensure tests pass**: `python3 manage.py test`
2. **Check code style**: Follow PEP 8
3. **Update documentation**: Document new features
4. **Update CHANGELOG**: Add entry for your changes
5. **Update ROADMAP** *(mandatory if your change touches a roadmap item)*: see [Roadmap discipline](#roadmap-discipline) below
6. **Rebase on main**: Ensure your branch is up to date

### PR Checklist

- [ ] Code follows project style guidelines
- [ ] Tests written and passing
- [ ] Documentation updated
- [ ] CHANGELOG.md updated
- [ ] **ROADMAP.md updated** if the change touches a roadmap item (mark shipped phases, annotate sub-phases with version numbers, move planned items to in-progress, add new items as planned)
- [ ] No merge conflicts
- [ ] Commit messages are clear
- [ ] Security considerations addressed (authorization, customer isolation, input validation, credentials, timeouts) as required by the [engineering standards](docs/standards/ENGINEERING_STANDARDS.md)
- [ ] Security fixes come with a regression test that fails without the fix
- [ ] No new warnings, lint violations or scanner findings; any exception is a reviewed, per-finding register entry (scope, justification, evidence, owner, expiry)
- [ ] No secrets, real customer data or production hosts in code, tests or fixtures (synthetic test data only)

### Roadmap discipline

`docs/ROADMAP.md` is the single source of truth for shipped + in-progress + planned features. It's rendered live in **four** places:

- **In-app HTML** at `/core/roadmap/`
- **About page** card (`/core/about/`)
- **GitHub** at the file directly
- **Polling JSON feed** at `/core/roadmap.json` — for external dashboards / status pages / customer portals

**Rule**: every release that adds, extends, or completes a feature MUST update `docs/ROADMAP.md` in the same commit. Don't split it.

How to apply (sub-bullet version annotations):
- Annotate the matching bullet with the version: `*(shipped v3.17.NNN)*` or `*(partial — X shipped v3.17.NNN; Y deferred)*`
- For new feature requests not yet on the roadmap, ADD them as planned items first
- Update the **Sizing table** at the bottom when adding new phases
- AI-assisted features must be tagged **OPTIONAL AI**

How to apply (phase-header status — REQUIRED for the JSON feed):
- The JSON feed parses each `## Phase N — Title ...` header to compute status. Use **one of these markers** on the header line:
  - `[planned]` (or no marker)
  - `[in progress]`
  - `[shipped — v3.17.NNN]` ← preferred when a single-version phase completes
  - `[complete]` ← preferred when the entire phase including sub-phases is done
  - `**— shipped**` or `**— complete**` (legacy inline form, still parseable)
- **When a phase completes, always update the header marker** — otherwise the website's polling shows it as planned. The JSON feed enums status as `planned` / `in_progress` / `shipped` / `complete`.

**Wording rule**: roadmap prose may not position the project as "X parity" or "matches Y's wedge" against named competitors. Describe what the product does on its own merits. Integration listings (e.g. "We integrate with ConnectWise Manage") ARE factual feature statements and should remain.

### PR Description Template

```markdown
## Description
Brief description of what this PR does

## Type of Change
- [ ] Bug fix (non-breaking change which fixes an issue)
- [ ] New feature (non-breaking change which adds functionality)
- [ ] Breaking change (fix or feature that would cause existing functionality to not work as expected)
- [ ] Documentation update

## Testing
Describe the tests you ran and how to reproduce them

## Screenshots
If applicable, add screenshots

## Checklist
- [ ] Tests pass locally
- [ ] Documentation updated
- [ ] CHANGELOG updated
- [ ] No security issues introduced
```

## 🎨 Coding Standards

### Python Style Guide

Follow **PEP 8** with these specifics:

```python
# Good
def calculate_total_cost(items, tax_rate=0.0):
    """Calculate total cost including tax."""
    subtotal = sum(item.price for item in items)
    return subtotal * (1 + tax_rate)

# Bad
def calc_cost(i,t=0):
    s=sum([x.price for x in i])
    return s*(1+t)
```

### Django Best Practices

- Use Django ORM instead of raw SQL when possible
- Always use parameterized queries
- Follow Django's model conventions
- Use Django's built-in authentication and permissions
- Validate all user input
- Escape output to prevent XSS

### Security Practices

The full, binding standard is [docs/standards/ENGINEERING_STANDARDS.md](docs/standards/ENGINEERING_STANDARDS.md); the short version:

- **Never commit secrets** - Use environment variables
- **Validate input** - Never trust user input
- **Parameterize queries** - Prevent SQL injection
- **Escape output** - Prevent XSS
- **Check permissions** - Verify user authorization
- **Log security events** - Use audit logging
- **Encrypt sensitive data** - Use provided encryption utilities

### Code Organization

```
clientst0r/
├── core/             # Core functionality
├── vault/            # Password vault
├── assets/           # Asset management
├── docs/             # Knowledge base app
├── monitoring/       # Website & infrastructure monitoring
├── integrations/     # PSA integrations
├── config/           # Django settings
├── templates/        # HTML templates
├── static/           # CSS, JS, images
└── scripts/          # Utility scripts
```

## 🧪 Testing

### Running Tests

```bash
# Run all tests
python3 manage.py test

# Run specific app tests
python3 manage.py test core

# Run specific test
python3 manage.py test core.tests.test_models.OrganizationTestCase

# Run with coverage
coverage run --source='.' manage.py test
coverage report
coverage html  # Generate HTML report
```

### Writing Tests

```python
from django.test import TestCase
from core.models import Organization

class OrganizationTestCase(TestCase):
    def setUp(self):
        """Set up test data."""
        self.org = Organization.objects.create(
            name="Test Org",
            slug="test-org"
        )

    def test_organization_creation(self):
        """Test organization is created correctly."""
        self.assertEqual(self.org.name, "Test Org")
        self.assertEqual(self.org.slug, "test-org")

    def test_organization_str(self):
        """Test string representation."""
        self.assertEqual(str(self.org), "Test Org")
```

### Test Coverage Goals

Targets from the [engineering standards](docs/standards/ENGINEERING_STANDARDS.md#coverage-and-duplication-targets):
production code at least 80% (90% long term), security-sensitive code 95%, new code 90%, duplicate code below 5%.
They are enforced as a ratchet from the measured baseline (`docs/QUALITY_BASELINE.md`): a change must not lower
coverage without an explanation. Never raise the number by excluding untested production files or weakening tests.
How to run and measure tests: [docs/TESTING.md](docs/TESTING.md).

## 📚 Documentation

### Code Documentation

```python
def encrypt_password(plaintext: str, master_key: bytes) -> str:
    """
    Encrypt a password using AES-GCM.

    Args:
        plaintext: The plaintext password to encrypt
        master_key: The master encryption key (32 bytes)

    Returns:
        Base64-encoded string containing nonce + ciphertext

    Raises:
        ValueError: If master_key is invalid
        EncryptionError: If encryption fails

    Example:
        >>> encrypted = encrypt_password("mypassword", master_key)
        >>> decrypted = decrypt_password(encrypted, master_key)
        >>> assert decrypted == "mypassword"
    """
    # Implementation here
```

### User Documentation

- Update README.md, FEATURES.md, or SECURITY.md as appropriate
- Include screenshots for UI changes
- Provide examples for new features
- Document new features in commit messages and pull requests

### Commit Messages

Follow conventional commits:

```
type(scope): brief description

Longer description if needed

Fixes #123
```

Types:
- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation only
- `style`: Code style changes
- `refactor`: Code refactoring
- `test`: Adding/updating tests
- `chore`: Maintenance tasks

Examples:
```
feat(vault): add password generator with strength meter

Implements secure password generation with configurable options:
- Length (8-128 characters)
- Character types (uppercase, lowercase, digits, symbols)
- Real-time strength calculation
- Have I Been Pwned integration

Fixes #42
```

## 🔍 Code Review Process

### What We Look For

- **Functionality**: Does it work as intended?
- **Code Quality**: Is it readable and maintainable?
- **Tests**: Are there adequate tests?
- **Security**: Are there security implications?
- **Performance**: Is it efficient?
- **Documentation**: Is it documented?

### Review Timeline

- **Initial Review**: Within 3 business days
- **Follow-up**: Within 2 business days after changes
- **Merge**: After 1 approval from maintainer

## 🏷️ Issue and PR Labels

- `bug` - Something isn't working
- `enhancement` - New feature or request
- `documentation` - Documentation improvements
- `good first issue` - Good for newcomers
- `help wanted` - Extra attention needed
- `security` - Security-related issue
- `wontfix` - Will not be worked on
- `duplicate` - Duplicate issue/PR
- `invalid` - Invalid issue/PR

## 🎁 Recognition

Contributors are recognized in:
- CHANGELOG.md for their contributions
- GitHub contributor graph
- Project README (for significant contributions)

## 🐾 Luna's Development Tips

1. **Write tests first** - TDD helps catch issues early
2. **Keep PRs focused** - One feature or fix per PR
3. **Document as you go** - Future you will thank present you
4. **Ask questions** - No question is too small
5. **Review others' code** - Learn from the community
6. **Be patient** - Quality reviews take time
7. **Celebrate successes** - You're contributing to open source! 🎉

## 📞 Getting Help

- **GitHub Issues**: For bugs and features
- **GitHub Discussions**: For questions and ideas
- **Email**: agit8or@agit8or.net for private inquiries

## 📄 License

By contributing, you agree that your contributions will be licensed under the MIT License.

---

**Thank you for contributing to Clientst0r! 🐕**

*Reviewed by Luna the German Shepherd*
