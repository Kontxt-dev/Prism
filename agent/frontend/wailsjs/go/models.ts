export namespace agent {
	
	export class Status {
	    connected: boolean;
	    online: boolean;
	    api_url: string;
	    device_id?: string;
	    project_id?: string;
	    root_path?: string;
	    last_sync?: string;
	    last_message?: string;
	    indexing: boolean;
	    file_count: number;
	    symbol_count: number;
	
	    static createFrom(source: any = {}) {
	        return new Status(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.connected = source["connected"];
	        this.online = source["online"];
	        this.api_url = source["api_url"];
	        this.device_id = source["device_id"];
	        this.project_id = source["project_id"];
	        this.root_path = source["root_path"];
	        this.last_sync = source["last_sync"];
	        this.last_message = source["last_message"];
	        this.indexing = source["indexing"];
	        this.file_count = source["file_count"];
	        this.symbol_count = source["symbol_count"];
	    }
	}

}

export namespace store {
	
	export class Config {
	    api_url: string;
	    device_token: string;
	    device_id: string;
	    project_id?: string;
	    root_path?: string;
	
	    static createFrom(source: any = {}) {
	        return new Config(source);
	    }
	
	    constructor(source: any = {}) {
	        if ('string' === typeof source) source = JSON.parse(source);
	        this.api_url = source["api_url"];
	        this.device_token = source["device_token"];
	        this.device_id = source["device_id"];
	        this.project_id = source["project_id"];
	        this.root_path = source["root_path"];
	    }
	}

}

