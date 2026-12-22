"""Runner-side adapters for caller-owned SDK clients. Install only the SDKs you use."""

from .replay import Answer


def openai(client, model, system):
    def predict(case):
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": case.prompt},
            ],
            max_tokens=1024,
        )
        choice = response.choices[0]
        if choice.finish_reason != "stop":
            raise ValueError("Incomplete response")
        return Answer(
            text=choice.message.content,
            tokens=response.usage.total_tokens if response.usage else None,
        )

    return predict


def anthropic(client, model, system):
    def predict(case):
        result = client.messages.create(
            model=model,
            system=system,
            max_tokens=1024,
            messages=[{"role": "user", "content": case.prompt}],
        )
        if (
            result.stop_reason != "end_turn"
            or not result.content
            or any(item.type != "text" for item in result.content)
        ):
            raise ValueError("Expected a complete text answer")
        return Answer(
            text="".join(item.text for item in result.content),
            tokens=result.usage.input_tokens + result.usage.output_tokens,
        )

    return predict


def ollama(client, model, system):
    def predict(case):
        result = client.chat(
            model=model,
            stream=False,
            options={"num_predict": 1024},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": case.prompt},
            ],
        )
        if not result.done or result.done_reason != "stop":
            raise ValueError("Incomplete response")
        return Answer(
            text=result.message.content,
            tokens=(
                result.prompt_eval_count + result.eval_count
                if result.prompt_eval_count is not None and result.eval_count is not None
                else None
            ),
        )

    return predict


def transformers(pipeline):
    """Local Hugging Face text-generation pipeline with a caller-pinned revision."""

    def predict(case):
        result = pipeline(case.prompt, return_full_text=False, max_new_tokens=1024, do_sample=False)
        if len(result) != 1:
            raise ValueError("Expected one generation")
        return Answer(text=result[0]["generated_text"])

    return predict
