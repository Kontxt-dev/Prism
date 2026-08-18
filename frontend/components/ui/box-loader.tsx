import type React from "react";
import { cn } from "@/lib/utils";

import "./box-loader.css";

type BoxLoaderProps = {
  className?: string;
  /** Visual size of each cube edge. Defaults to 32px. */
  size?: number;
  /** Loop duration in ms. Defaults to 800. */
  duration?: number;
  /** Show the extruded Kontxt mark above the cubes. Defaults to true. */
  showLabel?: boolean;
};

/**
 * 3D isometric box loader — from 21st.dev (@jatin-yadav05/box-loader).
 * @see https://21st.dev/@jatin-yadav05/components/box-loader
 */
const BoxLoader: React.FC<BoxLoaderProps> = ({
  className,
  size = 32,
  duration = 800,
  showLabel = true,
}) => {
  return (
    <div
      className={cn("box-loader-stack", className)}
      role="status"
      aria-label="Loading Kontxt"
      style={
        {
          "--box-size": `${size}px`,
          "--box-duration": `${duration}ms`,
        } as React.CSSProperties
      }
    >
      {showLabel && (
        <p className="box-loader-label font-display" aria-hidden>
          Kontxt
        </p>
      )}
      <div className="box-loader">
        <div className="boxes">
          <div className="box box-1">
            <div className="face face-front" />
            <div className="face face-right" />
            <div className="face face-top" />
            <div className="face face-back" />
          </div>
          <div className="box box-2">
            <div className="face face-front" />
            <div className="face face-right" />
            <div className="face face-top" />
            <div className="face face-back" />
          </div>
          <div className="box box-3">
            <div className="face face-front" />
            <div className="face face-right" />
            <div className="face face-top" />
            <div className="face face-back" />
          </div>
          <div className="box box-4">
            <div className="face face-front" />
            <div className="face face-right" />
            <div className="face face-top" />
            <div className="face face-back" />
          </div>
        </div>
      </div>
      <span className="sr-only">Loading…</span>
    </div>
  );
};

export default BoxLoader;
