"""
Text Chunker for SocialReach AI Knowledge Base.
Splits extracted document texts into semantically coherent chunks respecting paragraph,
sentence, and heading boundaries with configurable token size and overlap.
"""
from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional


class TextChunker:
    """Intelligently chunks text into token-bounded semantic segments."""

    DEFAULT_CHUNK_SIZE_TOKENS = 800
    DEFAULT_OVERLAP_TOKENS = 120

    def __init__(
        self,
        chunk_size_tokens: int = DEFAULT_CHUNK_SIZE_TOKENS,
        overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
    ):
        self.chunk_size = max(100, chunk_size_tokens)
        self.overlap = max(0, min(overlap_tokens, self.chunk_size // 2))

    @staticmethod
    def count_tokens(text: str) -> int:
        """Counts tokens using tiktoken cl100k_base or fallback heuristic."""
        try:
            import tiktoken
            encoding = tiktoken.get_encoding("cl100k_base")
            return len(encoding.encode(text))
        except Exception:
            return max(1, len(text) // 4)

    @staticmethod
    def compute_hash(text: str) -> str:
        """Computes SHA256 content hash."""
        return hashlib.sha256(text.strip().encode('utf-8')).hexdigest()

    def chunk_extracted_units(
        self, units: List[Dict[str, any]]
    ) -> List[Dict[str, any]]:
        """
        Takes list of units: [{'text': str, 'page': int or None, 'heading': str or None}]
        and returns list of chunks:
        [{
            'chunk_index': int,
            'content': str,
            'content_hash': str,
            'token_count': int,
            'page_number': int or None,
            'heading': str or None,
        }]
        """
        all_chunks = []
        global_index = 0

        for unit in units:
            raw_text = unit.get('text', '').strip()
            page = unit.get('page')
            heading = unit.get('heading')

            if not raw_text:
                continue

            unit_chunks = self.chunk_text(
                text=raw_text,
                page_number=page,
                heading=heading,
                start_index=global_index,
            )

            all_chunks.extend(unit_chunks)
            global_index += len(unit_chunks)

        return all_chunks

    def chunk_text(
        self,
        text: str,
        page_number: Optional[int] = None,
        heading: Optional[str] = None,
        start_index: int = 0,
    ) -> List[Dict[str, any]]:
        """Splits a single block of text into overlapping semantic chunks."""
        text = text.strip()
        if not text:
            return []

        total_tokens = self.count_tokens(text)
        if total_tokens <= self.chunk_size:
            return [{
                'chunk_index': start_index,
                'content': text,
                'content_hash': self.compute_hash(text),
                'token_count': total_tokens,
                'page_number': page_number,
                'heading': heading,
            }]

        # Split text into natural semantic units: paragraphs first
        paragraphs = [p.strip() for p in re.split(r'\n{2,}', text) if p.strip()]

        # Sub-divide oversized paragraphs into sentences if needed
        atomic_blocks = []
        for p in paragraphs:
            p_tokens = self.count_tokens(p)
            if p_tokens > self.chunk_size:
                # Split paragraph by sentence boundaries
                sentences = re.split(r'(?<=[.!?])\s+', p)
                current_sent_group = []
                current_sent_tokens = 0
                for sent in sentences:
                    stok = self.count_tokens(sent)
                    if current_sent_tokens + stok > self.chunk_size and current_sent_group:
                        atomic_blocks.append(" ".join(current_sent_group))
                        current_sent_group = [sent]
                        current_sent_tokens = stok
                    else:
                        current_sent_group.append(sent)
                        current_sent_tokens += stok
                if current_sent_group:
                    atomic_blocks.append(" ".join(current_sent_group))
            else:
                atomic_blocks.append(p)

        # Assemble atomic blocks into chunks with sliding window overlap
        chunks = []
        current_chunk_blocks = []
        current_chunk_tokens = 0
        chunk_idx = start_index

        for block in atomic_blocks:
            b_tokens = self.count_tokens(block)

            if current_chunk_tokens + b_tokens > self.chunk_size and current_chunk_blocks:
                # Emit current chunk
                chunk_content = "\n\n".join(current_chunk_blocks).strip()
                chunks.append({
                    'chunk_index': chunk_idx,
                    'content': chunk_content,
                    'content_hash': self.compute_hash(chunk_content),
                    'token_count': self.count_tokens(chunk_content),
                    'page_number': page_number,
                    'heading': heading,
                })
                chunk_idx += 1

                # Calculate overlap: retain trailing blocks that sum up to <= overlap_tokens
                overlap_blocks = []
                overlap_tokens_count = 0
                for prev_block in reversed(current_chunk_blocks):
                    ptok = self.count_tokens(prev_block)
                    if overlap_tokens_count + ptok <= self.overlap:
                        overlap_blocks.insert(0, prev_block)
                        overlap_tokens_count += ptok
                    else:
                        break

                current_chunk_blocks = overlap_blocks + [block]
                current_chunk_tokens = overlap_tokens_count + b_tokens
            else:
                current_chunk_blocks.append(block)
                current_chunk_tokens += b_tokens

        # Emit remaining blocks
        if current_chunk_blocks:
            chunk_content = "\n\n".join(current_chunk_blocks).strip()
            chunks.append({
                'chunk_index': chunk_idx,
                'content': chunk_content,
                'content_hash': self.compute_hash(chunk_content),
                'token_count': self.count_tokens(chunk_content),
                'page_number': page_number,
                'heading': heading,
            })

        return chunks
