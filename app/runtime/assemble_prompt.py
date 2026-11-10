def assemble_prompt(
    platform_rules: str,
    internal_prompt: str,
    external_prompt: str,
    case_details: str,
) -> str:
    """Keep the locked prompt sections ahead of client configuration."""
    return "\n\n".join((platform_rules, internal_prompt, external_prompt, case_details))
