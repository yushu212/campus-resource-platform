import { defineTool } from '@deepseek-ai/dsh-tools';
import { createToolDefinitions } from './tools.js';

export const name = 'campus-resource-agent';
export const inject = ['tools'];

function addTool(ctx, definition) {
  ctx.tools.register(defineTool({
    output: {
      schema: { type: 'object', additionalProperties: true },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }],
    },
    ...definition,
  }));
}

export function apply(ctx) {
  for (const definition of createToolDefinitions()) {
    addTool(ctx, definition);
  }
}
